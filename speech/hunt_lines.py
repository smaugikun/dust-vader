"""Discover hunt_voice/<voice>/<language>/<event>-<number>.wav at startup."""

import random
import re
from collections import deque
from pathlib import Path

from controller import ROOT

FOLDER = ROOT / "hunt_voice"
START, SEARCH, SPOTTED, LOST, CAUGHT = "start", "search", "spotted", "lost", "caught"
EVENTS = (START, SEARCH, SPOTTED, LOST, CAUGHT)
FILE_NAME = re.compile(r"([a-z]+)-([1-9][0-9]*)\.wav", re.ASCII | re.IGNORECASE)
GAPS = {"Normal": (45, 15), "Chatty": (23, 12), "Quiet": (68, 45)}
TALK_LEVELS = tuple(GAPS)


def discover(folder: Path) -> dict[str, dict[str, dict[str, list[Path]]]]:
    packs = {}
    if not folder.is_dir():
        return packs
    for voice in sorted(folder.iterdir()):
        if not voice.is_dir() or voice.name.startswith("."):
            continue
        for language in sorted(voice.iterdir()):
            if not language.is_dir() or language.name.startswith("."):
                continue
            events = {}
            for file in sorted(language.iterdir()):
                match = FILE_NAME.fullmatch(file.name)
                if match and match[1].lower() in EVENTS and file.is_file():
                    events.setdefault(match[1].lower(), []).append(file)
            if events:
                packs.setdefault(voice.name, {})[language.name] = events
    return packs


def _next(current: str, choices: list[str]) -> str:
    return choices[(choices.index(current) + 1) % len(choices)] if choices else ""


class VoicePacks:
    """Only choose audio from the selected language. Missing events stay silent."""

    def __init__(self, voice: str = "", language: str = "") -> None:
        self.packs = discover(FOLDER)
        # Keep selections made before the two voice folders were renamed.
        if not isinstance(voice, str):
            voice = ""
        if voice not in self.packs:
            voice = {"prahec": "dusty", "hal": "hal9000"}.get(voice, voice)
        default = "marvin" if "marvin" in self.packs else next(iter(self.packs), "")
        self.voice = voice if voice in self.packs else default
        self._preferred = language if isinstance(language, str) else ""
        self._select_language()
        self._recent: deque[Path] = deque(maxlen=4)

    @property
    def label(self) -> str:
        return {"hal9000": "HAL 9000", "hal9001": "HAL 9001", "glados": "GLaDOS"}.get(
            self.voice, self.voice[:1].upper() + self.voice[1:] or "No voices"
        )

    def _select_language(self) -> None:
        choices = self.packs.get(self.voice, {})
        self.language = self._preferred if self._preferred in choices else next(iter(choices), "")

    def next_voice(self) -> None:
        self.voice = _next(self.voice, list(self.packs))
        self._select_language()

    def next_language(self) -> None:
        self._preferred = _next(self.language, list(self.packs.get(self.voice, {})))
        self._select_language()

    def pick(self, event: str, *, preview: bool = False) -> Path | None:
        events = self.packs.get(self.voice, {}).get(self.language, {})
        if not events:
            return None
        options = events.get(event)
        if not options:
            if not preview:
                return None
            options = next(iter(events.values()))
        fresh = [path for path in options if path not in self._recent]
        if not fresh and len(options) > 1:
            fresh = [path for path in options if path != self._recent[-1]]
        choice = random.choice(fresh or options)
        self._recent.append(choice)
        return choice
