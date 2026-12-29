"""The language model that thinks for the robot, on this PC's graphics card.

It runs in an Ollama of its own that starts with the controller and ends with it, so
the model is loaded before the first hunt and stays loaded between hunts. The model receives pictures over loopback.
"""

import base64
import http.client
import itertools
import json
import os
import queue
import shutil
import signal
import socket
import subprocess
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from children import end_with_controller
from robot import LOGS, Log

PROGRAM = Path(
    shutil.which("ollama") or Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
)
LOCAL_MODELS = Path(__file__).with_name("models")
MODELS = Path(
    os.environ.get("OLLAMA_MODELS")
    or (LOCAL_MODELS if LOCAL_MODELS.is_dir() else Path.home() / ".ollama" / "models")
)
MODEL = os.environ.get("VACUUM_QWEN_MODEL") or "qwen3.5:9b"
QWEN_35 = MODEL.partition(":")[0] == "qwen3.5"
LONGEST_ANSWER = 20.0  # seconds
LOADS_WITHIN = 120.0


class Mind:
    def __init__(self, log: Log) -> None:
        self.ready = False
        self.failed = False
        self._log = log
        self._port = 0
        self._stopping = threading.Event()
        self._server: subprocess.Popen[bytes] | None = None
        # Answered one at a time, urgent ones first, then in the order asked.
        self._questions: queue.PriorityQueue[tuple[bool, int, Future[dict[str, Any]] | None, tuple[Any, ...]]] = (
            queue.PriorityQueue()
        )
        self._asked = itertools.count()
        self._worker = threading.Thread(target=self._answer, daemon=True)
        self._worker.start()

    @staticmethod
    def is_set_up() -> bool:
        return PROGRAM.exists() and MODELS.exists()

    @property
    def running(self) -> bool:
        return self._server is not None and self._server.poll() is None

    def start(self) -> None:
        self._stop_server()
        self.failed = False
        self._stopping = threading.Event()
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self._port = free.getsockname()[1]
        settings = {
            "OLLAMA_HOST": f"127.0.0.1:{self._port}",
            "OLLAMA_MODELS": str(MODELS),
            "OLLAMA_NO_CLOUD": "1",
            "OLLAMA_KEEP_ALIVE": "-1",  # for as long as the controller runs
        }
        with (LOGS / "ai.log").open("w", encoding="utf-8") as output:
            self._server = subprocess.Popen(
                [str(PROGRAM), "serve"],
                env={**os.environ, **settings},
                stdout=output,
                stderr=output,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                start_new_session=os.name != "nt",
            )
        if os.name == "nt" and not end_with_controller(self._server):
            self._log.add("Ollama not tied to the controller")
        threading.Thread(target=self._wake_up, args=(self._port, self._stopping), daemon=True).start()

    def stop(self) -> None:
        """Final controller shutdown. Between hunts use forget() to keep the worker warm."""
        self._stop_server()
        self._questions.put((False, next(self._asked), None, ()))

    def _stop_server(self) -> None:
        self._stopping.set()
        self.ready = False
        self.forget()
        if self._server and self._server.poll() is None:
            if os.name != "nt":
                try:
                    os.killpg(self._server.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                self._server = None
                return
            # the model runs in a child of the server, so both have to go
            subprocess.Popen(
                ["taskkill", "/F", "/T", "/PID", str(self._server.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        self._server = None

    def ask(
        self, question: str, answer: dict[str, Any], pictures: list[bytes], *, urgent: bool = False
    ) -> "Future[dict[str, Any]]":
        """The answer comes later, with what `answer` describes in it (JSON Schema properties).
        An urgent question goes before those still waiting, but doesn't interrupt the one being answered."""
        future: Future[dict[str, Any]] = Future()
        self._questions.put((not urgent, next(self._asked), future, (question, answer, pictures)))
        return future

    def forget(self) -> None:
        """Drop the questions still waiting, such as those of a hunt that has ended."""
        while True:
            try:
                *_, future, _ = self._questions.get_nowait()
            except queue.Empty:
                return
            if future is not None:
                future.cancel()
            self._questions.task_done()

    def _answer(self) -> None:
        while True:
            _, _, future, request = self._questions.get()
            try:
                if future is None:
                    return
                if future.set_running_or_notify_cancel():
                    try:
                        future.set_result(ask(self._port, *request, LONGEST_ANSWER))
                    except Exception as error:
                        future.set_exception(error)
            finally:
                # Do not keep the last JPEG or error traceback while idle.
                del request, future
                self._questions.task_done()

    def _wake_up(self, port: int, stopping: threading.Event) -> None:
        began = time.monotonic()
        while not stopping.wait(0.2):
            try:
                _call(port, "GET", "/api/version", None, timeout=2)
                _call(port, "POST", "/api/chat", {"model": MODEL, "options": OPTIONS}, LOADS_WITHIN)
            except (OSError, http.client.HTTPException, ValueError) as error:
                if time.monotonic() - began < LOADS_WITHIN and not isinstance(error, ValueError):
                    continue  # it's still starting
                if not stopping.is_set():
                    self._log.add("mind failed", why=repr(error))
                    self.failed = True
                return
            if not stopping.is_set():
                self.ready = True
                self._log.add("mind ready", after=round(time.monotonic() - began, 1))
            return


OPTIONS = {"temperature": 0.7, "num_ctx": 4096, "num_predict": 160}


def ask(
    port: int, question: str, answer: dict[str, Any], pictures: list[bytes], timeout: float
) -> dict[str, Any]:
    body = {
        "model": MODEL,
        "stream": False,
        "format": {"type": "object", "properties": answer, "required": list(answer)},
        "options": OPTIONS,
        "messages": [
            {"role": "user", "content": question, "images": [base64.b64encode(p).decode() for p in pictures]}
        ],
    }
    if QWEN_35:
        # Reasoning can consume the whole response budget before the JSON starts.
        body["think"] = False
        body["options"] = {**OPTIONS, "temperature": 0}
    reply: dict[str, Any] = json.loads(_call(port, "POST", "/api/chat", body, timeout)["message"]["content"])
    if not isinstance(reply, dict):
        raise ValueError("Expected an object from the vision model")
    return reply


def _call(port: int, method: str, path: str, body: dict[str, Any] | None, timeout: float) -> Any:
    # not urllib: that would hand the picture to a proxy if Windows has one set
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request(method, path, json.dumps({"stream": False, **body}) if body else None)
        answer = connection.getresponse()
        text = answer.read()
        if answer.status != 200:
            raise ValueError(f"Ollama returned HTTP {answer.status}")
        return json.loads(text)
    finally:
        connection.close()
