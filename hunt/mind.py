"""Run a local llama.cpp vision worker for the lifetime of the controller."""

import base64
import http.client
import itertools
import json
import os
import queue
import socket
import subprocess
import threading
import time
from concurrent.futures import Future
from typing import Any

import av
import numpy as np

from controller.camera import jpeg
from controller.children import end_with_controller
from controller.robot import LOGS, Log
from setup.model_settings import (
    CUDA_RUNTIME,
    RUNTIME,
    has_model,
    model_device,
    model_directory,
)

LONGEST_ANSWER = 20.0  # seconds
LOADS_WITHIN = 120.0


class Mind:
    def __init__(self, log: Log) -> None:
        self.ready = False
        self.failed = False
        self._log = log
        self._port = 0
        self._lifecycle = threading.Lock()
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
        runtime = CUDA_RUNTIME if model_device() == "CUDA0" else RUNTIME
        return runtime.is_file() and has_model(model_directory())

    @property
    def running(self) -> bool:
        server = self._server
        return server is not None and server.poll() is None

    def start(self) -> None:
        with self._lifecycle:
            self._stop_server()
            self.failed = False
            self._stopping = threading.Event()
            device = model_device()
            if device == "auto" and CUDA_RUNTIME.is_file():
                try:
                    self._launch("CUDA0", fallback=True)
                    return
                except OSError as error:
                    self._log.add("CUDA launch failed, trying Vulkan", why=repr(error))
            self._launch(device)

    def _launch(self, device: str, fallback: bool = False) -> None:
        runtime = CUDA_RUNTIME if device == "CUDA0" else RUNTIME
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self._port = free.getsockname()[1]
        folder = model_directory()
        command = [
            str(runtime), "--model", str(folder / "model.gguf"), "--mmproj", str(folder / "mmproj.gguf"),
            "--host", "127.0.0.1", "--port", str(self._port), "--offline", "--no-ui", "--no-slots",
            "--alias", "dust-vader", "--parallel", "1", "--ctx-size", "4096", "--reasoning", "off",
            "--split-mode", "none",
        ]
        if device == "cpu":
            command.extend(["--device", "none", "--gpu-layers", "0", "--no-mmproj-offload"])
        elif device != "auto":
            command.extend(["--device", device, "--gpu-layers", "all"])
        # Ignore server options inherited from unrelated llama.cpp installations.
        env = {k: v for k, v in os.environ.items() if not k.startswith("LLAMA_")}
        if os.name != "nt":
            env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, (str(runtime.parent), env.get("LD_LIBRARY_PATH"))))
        with (LOGS / "ai.log").open("w", encoding="utf-8") as output:
            self._server = subprocess.Popen(
                command,
                env=env,
                stdout=output,
                stderr=output,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                start_new_session=os.name != "nt",
            )
        if os.name == "nt" and not end_with_controller(self._server):
            self._log.add("llama.cpp not tied to the controller")
        self._log.add("starting local vision model", device=device)
        threading.Thread(target=self._wake_up, args=(self._port, self._stopping, fallback), daemon=True).start()

    def stop(self) -> None:
        """Final controller shutdown. Between hunts use forget() to keep the worker warm."""
        with self._lifecycle:
            self._stop_server()
        self._questions.put((False, next(self._asked), None, ()))

    def _stop_server(self) -> None:
        self._stopping.set()
        self.ready = False
        self.forget()
        if self._server and self._server.poll() is None:
            self._server.terminate()
            try:
                self._server.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._server.kill()
                self._server.wait()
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

    def _wake_up(self, port: int, stopping: threading.Event, fallback: bool = False) -> None:
        began = time.monotonic()
        deadline = began + LOADS_WITHIN
        try:
            while not stopping.wait(0.2):
                if not self.running:
                    raise RuntimeError("llama.cpp exited during startup")
                if time.monotonic() >= deadline:
                    raise TimeoutError("Model did not finish loading")
                try:
                    _call(port, "GET", "/health", None, timeout=2)
                except (OSError, http.client.HTTPException):
                    continue
                # Warm the projector as well as the text model before allowing Hunt.
                frame = av.VideoFrame.from_ndarray(np.zeros((320, 320, 3), np.uint8), format="rgb24")
                ask(port, "Is a person visible?", {"person": {"type": "boolean"}},
                    [jpeg(frame)], max(1, deadline - time.monotonic()))
                with self._lifecycle:
                    if not stopping.is_set():
                        self.ready = True
                        self._log.add("mind ready", after=round(time.monotonic() - began, 1))
                return
        except Exception as error:
            with self._lifecycle:
                if stopping.is_set():
                    return
                if fallback:
                    self._log.add("CUDA warm-up failed, trying Vulkan", why=repr(error))
                    self._stop_server()
                    self._stopping = threading.Event()
                    try:
                        self._launch("auto")
                        return
                    except OSError as launch_error:
                        error = launch_error
                self._log.add("mind failed", why=repr(error))
                self.failed = True


def ask(
    port: int, question: str, answer: dict[str, Any], pictures: list[bytes], timeout: float
) -> dict[str, Any]:
    content = [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(p).decode()}}
        for p in pictures
    ]
    content.append({"type": "text", "text": question})
    body = {
        "model": "dust-vader",
        "temperature": 0,
        "max_tokens": 160,
        "stream": False,
        "response_format": {
            "type": "json_object",
            "schema": {"type": "object", "properties": answer, "required": list(answer)},
        },
        "messages": [{"role": "user", "content": content}],
    }
    result = _call(port, "POST", "/v1/chat/completions", body, timeout)
    try:
        reply = json.loads(result["choices"][0]["message"]["content"])
    except (IndexError, KeyError, TypeError) as error:
        raise ValueError("Invalid response from the vision model") from error
    if not isinstance(reply, dict) or not answer.keys() <= reply.keys():
        raise ValueError("Missing fields in vision model answer")
    for key, schema in answer.items():
        expected = {"boolean": bool, "array": list, "string": str}.get(schema.get("type"))
        if expected and not isinstance(reply[key], expected):
            raise ValueError(f"Unexpected type for {key}")
        if "enum" in schema and reply[key] not in schema["enum"]:
            raise ValueError(f"Unexpected value for {key}")
    return reply


def _call(port: int, method: str, path: str, body: dict[str, Any] | None, timeout: float) -> Any:
    # not urllib: that would hand the picture to a proxy if Windows has one set
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request(method, path, json.dumps(body) if body else None, {"Content-Type": "application/json"})
        answer = connection.getresponse()
        text = answer.read()
        if answer.status == 503 and path == "/health":
            raise ConnectionError("Model is still loading")
        if answer.status != 200:
            raise ValueError(f"llama.cpp returned HTTP {answer.status}")
        return json.loads(text)
    finally:
        connection.close()
