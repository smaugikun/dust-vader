"""What the vacuum says while hunting. The characters are in hunt_characters.json.

Place your own recordings in hunt_voice/<character>/. The words in [brackets]
tell the voice how to say a line. After changing a line, delete its recording and make it again.

A character with "razlicica" (version) has the lines of another one and its own recordings,
such as hal-en-start-1-v2.wav. Where it has none, it uses those of the other.
"""

import json
import random
import re
from collections import deque
from pathlib import Path
from typing import NamedTuple

FOLDER = Path(__file__).with_name("hunt_voice")
CHARACTERS = json.loads(Path(__file__).with_name("hunt_characters.json").read_text(encoding="utf-8"))["liki"]

START, SEARCH, SPOTTED, LOST, CAUGHT = "start", "search", "spotted", "lost", "caught"
EVENTS = {START: "zacetek", SEARCH: "isce", SPOTTED: "te_vidi", LOST: "te_izgubi", CAUGHT: "te_ujame"}
LANGUAGES = ["EN", "SL"]


class Line(NamedTuple):
    character: str
    language: str
    event: str
    number: int
    script: str

    @property
    def text(self) -> str:
        return " ".join(re.sub(r"\[.*?\]", "", self.script).split())

    @property
    def file(self) -> Path:
        character, version = CHARACTERS[self.character].get("razlicica", (self.character, ""))
        name = f"{character}-{self.language.lower()}-{self.event}-{self.number}"
        own = FOLDER / character / f"{name}-{version}.wav"
        return own if version and own.exists() else FOLDER / character / f"{name}.wav"


def name_of(character: str) -> str:
    return CHARACTERS[character].get("ime", character.capitalize())


def lines(character: str, language: str, event: str) -> list[Line]:
    speaker, _ = CHARACTERS[character].get("razlicica", (character, ""))
    said = CHARACTERS[speaker]["stanja"][EVENTS[event]]
    scripts = [f"{said['tag']} {line[language.lower()]}".strip() for line in said["replike"]]
    return [Line(character, language, event, number, script) for number, script in enumerate(scripts, 1)]


def every_line(character: str, language: str) -> list[Line]:
    return [line for event in EVENTS for line in lines(character, language, event)]


def recorded(character: str) -> list[str]:
    """The languages in which this character has all its recordings."""
    return [lang for lang in LANGUAGES if all(line.file.exists() for line in every_line(character, lang))]


class Script:
    """Whose lines are said and in which language. Picks them without repeating the last ones."""

    def __init__(self, character: str = "", language: str = "") -> None:
        self._said: deque[Line] = deque(maxlen=4)
        characters = self._characters()
        self.character = character if character in characters else characters[0]
        self._preferred = language
        self._keep_language()

    def next_character(self) -> None:
        self.character = _after(self.character, self._characters())
        self._keep_language()

    def next_language(self) -> None:
        self._preferred = _after(self.language, self._available)
        self._keep_language()

    def pick(self, event: str) -> Line:
        options = lines(self.character, self.language, event)
        fresh = [line for line in options if line not in self._said]
        line = random.choice(fresh or [line for line in options if line != self._said[-1]])
        self._said.append(line)
        return line

    def _characters(self) -> list[str]:
        return [name for name in CHARACTERS if recorded(name)] or list(CHARACTERS)

    def _keep_language(self) -> None:
        self._available = recorded(self.character) or ["EN"]
        self.language = self._preferred if self._preferred in self._available else self._available[0]


def _after(current: str, options: list[str]) -> str:
    return options[(options.index(current) + 1) % len(options)] if current in options else options[0]
