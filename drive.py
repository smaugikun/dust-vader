"""Drive the vacuum with the arrow keys, WASD, a controller or a browser.

Hold to move, let go to stop. Keys and the controller only work while this
window is in front; the browser page works for as long as it is open.
The robot has no reverse, so pulling back turns it around instead.
"""

import os

os.environ.setdefault("SDL_CHECK_VERSION", "0")
os.environ.setdefault("SDL_DOC_GENERATOR", "0")

import ctypes
import faulthandler
import subprocess
import sys
import textwrap
import threading
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path

import av
import sdl3

from controller import settings
from controller.camera import Camera
from controller.controls import (
    CANCEL,
    HOME,
    HUNT,
    STOP,
    TURN_AROUND,
    VOICE_COMMANDS,
    PullBack,
    sticks_to_buttons,
    together,
)
from controller.robot import (
    BATTERY,
    CARPET_BOOST,
    CHARGING,
    FORWARD,
    LEFT,
    LOGS,
    RIGHT,
    STATUS,
    STATUS_CHARGED,
    STATUS_CHARGING,
    STATUS_ERROR,
    STATUS_IDLE,
    STATUS_PAUSED,
    STATUS_REMOTE,
    STATUS_WAY_HOME_BROKEN_OFF,
    STATUSES_AT_DOCK,
    STATUSES_GOING_HOME,
    STATUSES_STATION_BUSY,
    SUCTION,
    SUCTION_SILENT,
    VOLUME,
    Button,
    Log,
    NoAnswer,
    Refused,
    Robot,
    RobotError,
)
from controller.web import WebPage
from hunt.brain import Brain, Mark
from hunt.exploration import room_inventory
from hunt.eyes import Eyes
from hunt.follow import Finder, Follower
from hunt.mind import Mind
from speech.hunt_lines import SEARCH, TALK_LEVELS, VoicePacks
from speech.voice import Voice

KEYS = {
    FORWARD: (sdl3.SDL_SCANCODE_UP, sdl3.SDL_SCANCODE_W),
    LEFT: (sdl3.SDL_SCANCODE_LEFT, sdl3.SDL_SCANCODE_A),
    RIGHT: (sdl3.SDL_SCANCODE_RIGHT, sdl3.SDL_SCANCODE_D),
}
OPTION_KEYS = {
    sdl3.SDL_SCANCODE_N: "announce",
    sdl3.SDL_SCANCODE_B: "talk",
    sdl3.SDL_SCANCODE_V: "voice",
    sdl3.SDL_SCANCODE_L: "language",
    sdl3.SDL_SCANCODE_T: "test",
    sdl3.SDL_SCANCODE_PAGEUP: "louder",
    sdl3.SDL_SCANCODE_PAGEDOWN: "quieter",
}
PAD_BUTTONS = {
    FORWARD: sdl3.SDL_GAMEPAD_BUTTON_DPAD_UP,
    LEFT: sdl3.SDL_GAMEPAD_BUTTON_DPAD_LEFT,
    RIGHT: sdl3.SDL_GAMEPAD_BUTTON_DPAD_RIGHT,
}

WIDTH = 960
PICTURE_HEIGHT = 540
TEXT_HEIGHT = 266
TEXT_SCALE = 1.6
BIG_TEXT = 2.4
LONGEST_TEXT = 74
LABEL_HEIGHT = 23
WHITE = 255, 255, 255
GREY = 200, 200, 200
YELLOW = 255, 210, 90
RED = 255, 120, 120
MARK_COLORS = {"goal": YELLOW, "doorway": (143, 199, 255), "person": (125, 255, 155), "nobody": GREY}

BURST = 0.4  # seconds from one short turn to the next
FULL = 0.9
REPEAT = 1.0  # seconds; a press seems to run out after about two

CIRCLE = 6.94  # seconds for a full turn, measured by hand; a hunt corrects it as it goes
SETTING_OFF = 10.0  # seconds it gets to show that it's on its way home
LEAVING_AT_MOST = 10.0  # seconds to get out of the dock
CLEAR_OF_DOCK = 2.0  # seconds off the contacts before it may turn: they part before it has rolled out

READY = {STATUS_IDLE, STATUS_PAUSED, STATUS_WAY_HOME_BROKEN_OFF}
DOCKED = {STATUS_IDLE, STATUS_CHARGING, STATUS_CHARGED}  # while it charges
STATION_BUSY = "The station is still working. Wait for it, or stop it in Xiaomi Home."
KEEPS_ITS_TASK = {STATUS_IDLE, STATUS_ERROR, *STATUSES_AT_DOCK}
QUIET_SETTINGS = ((SUCTION, SUCTION_SILENT, "suction_before"), (CARPET_BOOST, False, "boost_before"))


class Driver:
    """Makes the robot's buttons follow the wanted ones.

    Each wanted button comes with a strength up to 1. The robot has one speed, so
    less than full is done in bursts.
    """

    def __init__(self, robot: Robot, log: Log, follower: Follower | None = None):
        self.robot = robot
        self.log = log
        self.mode = ""  # or HUNT
        self._follower = follower
        self.vision_error = ""
        self.message = "Ready."
        self.driving = False
        self.battery = 0
        self.volume: int | None = None
        self._wait_for_release = False
        self.stop_unconfirmed = False
        self._entering_by = 0.0
        self._taking_over_by = 0.0
        self._error = ""
        self._next_look = 0.0
        self._status: int | None = None
        self._charging: int | None = None
        self._home_by = 0.0
        self._leaving_by = 0.0
        self._clear_since = 0.0
        self._left_dock = False
        self._since: dict[Button, float] = {}
        self._last_press = 0.0
        self._turning_around = False
        self._turn_began = 0.0
        saved = settings.load()
        self.recorded_voice = saved.get("voice_output") == "stream"
        self.announce = saved.get("hunt_prompts", True) is True
        talk = saved.get("hunt_talk")
        self.talk = talk if talk in TALK_LEVELS else TALK_LEVELS[0]
        self.voices = VoicePacks(saved.get("hunt_voice", saved.get("hunt_character", "")), saved.get("hunt_language", ""))
        self._next_preview = 0.0
        self.prompt_error = ""
        self.fan_status = ""

    def switch_voice(self, what: str) -> None:
        if what == "talk":
            self.talk = TALK_LEVELS[(TALK_LEVELS.index(self.talk) + 1) % len(TALK_LEVELS)]
            settings.save(hunt_talk=self.talk)
        elif what == "voice":
            self.voices.next_voice()
            settings.save(hunt_voice=self.voices.voice)
        else:
            self.voices.next_language()
            settings.save(hunt_language=self.voices.language)

    @staticmethod
    def _level(value):
        return value if type(value) is int and 0 <= value <= 100 else None

    def read_volume(self) -> None:
        try:
            self.volume = self._level(self.robot.get(VOLUME)[0])
        except (RobotError, OSError, IndexError):
            self.volume = None

    def set_volume(self, level: int) -> None:
        try:
            self.robot.set(VOLUME, max(0, min(100, level)))
        except (RobotError, OSError):
            self.log.add("Volume request failed")
        self.read_volume()
        self.message = f"Volume {self.volume}%." if self.volume is not None else "Volume unavailable."

    def change_volume(self, by: int) -> None:
        self.read_volume()
        if self.volume is None:
            self.message = "Volume unavailable. Check the connection."
            return
        self.set_volume(self.volume + by)

    def _quiet_suction(self, *, verify: bool = False) -> None:
        """Check again on entering remote mode, before the first press."""
        self.fan_status = "Fan unverified"
        try:
            levels = self.robot.get(SUCTION, CARPET_BOOST)
        except RobotError as error:
            self.log.add("suction failed", why=repr(error))
            return
        saved = settings.load()
        for (prop, quiet, key), before in zip(QUIET_SETTINGS, levels):
            if before is None or before == quiet:
                continue
            if saved.get(key) is None:
                settings.save(**{key: before})
            try:
                self.robot.set(prop, quiet)
            except RobotError as error:
                self.log.add("suction failed", why=repr(error))
        if verify:
            if levels[0] != SUCTION_SILENT or levels[1]:
                try:
                    levels = self.robot.get(SUCTION, CARPET_BOOST)
                except RobotError:
                    return
            self.log.add("remote fan", suction=levels[0], boost=levels[1])
            if levels[0] == SUCTION_SILENT:
                if levels[1] is None:
                    self.fan_status = "Boost unverified"
                else:
                    self.fan_status = "Boost on" if levels[1] else "Fan low"
            elif levels[0] is not None:
                self.fan_status = "Fan above low"

    def restore_suction(self) -> None:
        self.fan_status = ""
        saved = settings.load()
        for prop, _, key in QUIET_SETTINGS:
            if saved.get(key) is not None:
                try:
                    self.robot.set(prop, saved[key])
                    settings.save(**{key: None})
                except (RobotError, OSError) as error:
                    self.fan_status = "Fan restore failed"
                    self.log.add("suction restore failed", why=repr(error))

    def preview_blocked(self) -> str:
        if self.stop_unconfirmed:
            return self.message
        if self.robot.held or self._turning_around or self._home_by or self._leaving_by or self._error:
            return "Stop moving before testing the voice."
        if self.mode:
            return "Stop hunting before testing the voice."
        return ""

    def native_prompt(self, now: float) -> str:
        if blocked := self.preview_blocked():
            return blocked
        if now < self._next_preview:
            return "Wait for the voice preview to finish."
        try:
            self.robot.play_preview()
        except (RobotError, OSError) as exc:
            self.log.add("native voice failed", why=repr(exc))
            self.prompt_error = "Voice unavailable. Press T when stopped to retry."
            return self.prompt_error
        self.prompt_error = ""
        self._next_preview = now + 10
        self.log.add("native preview accepted")
        return "Playing the installed voice preview."

    def update(self, wanted: dict[Button, float], command: str = "") -> None:
        if command == STOP:
            self.stop_fully()
            return
        if self.stop_unconfirmed:
            return
        if self._error:  # stopping can take seconds, so the warning was drawn first
            self.message, self._error = self._error, ""
            self.stop()
            return
        if self._wait_for_release and command != HOME:
            self._wait_for_release = bool(wanted)
            return
        try:
            if command == HOME:
                self._go_home()
                return
            if self._leaving_by:
                self._watch_departure(wanted, command)
                return
            if self._entering_by:
                if command or (not wanted and not self.mode and not self._turning_around):
                    self.end_own_moves()
                    self.stop()
                else:
                    self._watch_remote()
                return
            wanted = self._steer(wanted, command)
            if self._leaving_by or self._wait_for_release:
                return
            if not wanted:
                self._taking_over_by = 0
            if wanted and not self.driving:
                self._start(wanted)
                return
            if self.driving:
                self._move(wanted)
            if time.monotonic() > self._next_look:
                self._look()
        except (RobotError, OSError) as error:
            self.volume = None
            self.log.add("error", kind=type(error).__name__)
            self.message = "Stopping... If it keeps moving, press the button on the robot!"
            self._error = str(error) if isinstance(error, RobotError) else "Connection lost."
            self._wait_for_release = True
            self.end_own_moves()

    def end_own_moves(self) -> None:
        self._turning_around = False
        if self.mode and self._follower:
            self.mode = ""
            self._follower.stop()
            self.log.add("hunt ended")

    def moving(self) -> str:
        if self._leaving_by:
            return "leaving dock"
        return " + ".join(button.name for button in self.robot.held) or "-"

    def sees(self, taken: float) -> tuple[str, list[Mark]]:
        """What the brain says it sees, and where that is in the picture that came in at this time."""
        if self.mode != HUNT or self._leaving_by or not self._follower:
            return "", []
        return self._follower.saw, self._follower.marks(taken)

    def stop(self) -> bool:
        if self.stop_unconfirmed:
            return False
        self._entering_by = self._taking_over_by = 0.0
        if not (self.driving or self.robot.held or self._leaving_by):
            return True
        self.driving = False
        self._leaving_by = 0.0
        stopped = self.robot.stop_all()
        self.log.add("stopped", confirmed=stopped)
        if not stopped:
            self.stop_unconfirmed = True
            self.message = "NO ANSWER: press the button on the robot to stop it!"
        return stopped

    def stop_fully(self) -> None:
        """End whatever it is doing: a hunt, driving, leaving the dock, going home or cleaning."""
        self.end_own_moves()
        self.driving = False
        self._home_by = self._leaving_by = 0.0
        self._entering_by = self._taking_over_by = 0.0
        self._error = ""
        self._wait_for_release = True  # a key or stick still held mustn't set it off again
        stopped = self.robot.stop_all()  # even when it seems still: an earlier stop may not have arrived
        try:
            status = self.robot.get(STATUS)[0]
            if status is None or status == STATUS_REMOTE:
                stopped = False
            elif status not in KEEPS_ITS_TASK:
                self.robot.stop_task()
                self.log.add("stop task", status=status)
        except (RobotError, OSError) as error:
            self.log.add("stop task failed", why=repr(error))
            stopped = False
        self.log.add("stopped fully", confirmed=stopped)
        self.stop_unconfirmed = not stopped
        self.message = "Stopped." if stopped else "NO ANSWER: press the button on the robot to stop it!"

    def _steer(self, wanted: dict[Button, float], command: str) -> dict[Button, float]:
        """Add the moves that run by themselves. Any other input ends them."""
        now = time.monotonic()
        if command == HUNT:
            self._start_hunt(now)
            if self._leaving_by:
                return {}
        if self.mode:
            if not wanted and command in ("", CANCEL, HUNT):
                return self._hunt(now)
            self.end_own_moves()
            self.message = "Stopped hunting."
        if self._turning_around and (wanted or command):
            self._turning_around = False
            self.message = "Turn ended."
            return wanted
        if command == TURN_AROUND:
            self._turning_around, self._turn_began = True, 0.0
            self.log.add("spin", why=command)
            self.message = "Turning around."
        if not self._turning_around:
            return wanted

        if not self._turn_began and RIGHT in self.robot.held:
            self._turn_began = now
        if self._turn_began and now - self._turn_began >= CIRCLE / 2:
            self._turning_around = False
            self.message = "Driving."
            return {}
        return {RIGHT: 1.0}

    def _can_hunt(self) -> bool:
        return (
            type(self.battery) is int
            and 20 < self.battery <= 100
            and self._status in READY | DOCKED | {STATUS_REMOTE}
            and self._charging is not None
        )

    def _start_hunt(self, now: float) -> None:
        if self.vision_error:
            self.message = self.vision_error
        elif not self._follower:
            self.message = "Hunting needs the camera."
        elif not self._follower.ready:
            self.message = "Wait for the camera picture, then try again."
        elif not self.mode:
            self._turning_around = False
            if self.robot.held:
                self._move({})
            self._look()
            if self._status in STATUSES_STATION_BUSY:
                self.message = STATION_BUSY
                return
            if not self._can_hunt():
                self.message = "Hunt needs over 20% battery and an idle or docked vacuum."
                return
            try:
                if not self._follower.brain.prepare_model():
                    self.message = "Hunt model loading. Try again shortly or check F2 model settings."
                    return
            except OSError:
                self.message = "Cannot start the Hunt model. Check F2 model settings."
                return
            self.mode = HUNT
            if self._charging == 1 and self._status in DOCKED:
                self._leave_dock()
                return
            self._follower.start(now)
            self.log.add("hunt started")

    def _hunt(self, now: float) -> dict[Button, float]:
        assert self._follower
        held = self.robot.held[-1] if self.robot.held else None
        button = self._follower.steer(now, 360 / CIRCLE, held)
        self.message = self._follower.message
        if self._follower.gave_up:
            if self._follower.vision_failed:
                self.vision_error = self._follower.gave_up
            self.end_own_moves()
            self.message = self._follower.gave_up
        return {button: 1.0} if button else {}

    def _go_home(self) -> None:
        self.end_own_moves()
        self._wait_for_release = True
        if not self.stop():
            return
        self.restore_suction()
        self.robot.go_home()
        self.log.add("go home")
        self._home_by = time.monotonic() + SETTING_OFF
        self.message = "Sending it home."

    def _watch_way_home(self, status: int | None, charging: int | None) -> None:
        now = time.monotonic()
        if charging == 1 or status in STATUSES_AT_DOCK:
            self.message = "It's home."
            self._home_by = 0.0
        elif status in STATUSES_GOING_HOME:
            self.message = "On its way home. Push a stick to take over."
            self._home_by = now + SETTING_OFF
        elif now > self._home_by:
            self.message = f"It isn't going home (status {status})."
            self._home_by = 0.0

    def _leave_dock(self) -> None:
        self._home_by = self._clear_since = self._next_look = 0.0
        self._left_dock = False
        self._leaving_by = time.monotonic() + LEAVING_AT_MOST
        self.message = "Leaving the dock." if self.mode else "Leaving the dock. Let go to stop."
        self.log.add("leave dock", mode=self.mode)
        try:
            self._quiet_suction()
            self.robot.enter_remote()
        except Refused as error:  # so it stays where it is
            self.log.add("leave dock refused", why=str(error), status=self._status)
            self._give_up_leaving(f"It can't leave the dock now. {error}")

    def _watch_departure(self, wanted: dict[Button, float], command: str) -> None:
        now = time.monotonic()
        if (self.mode and (wanted or command not in ("", CANCEL))) or (
            not self.mode and (command or FORWARD not in wanted)
        ):
            self._give_up_leaving("Stopped leaving the dock.")
            return
        if self.mode and not self._follower.brain.model_ready:
            self._give_up_leaving("Hunt model stopped. Check F2 model settings.")
            return
        if now >= self._leaving_by or (self.mode and not self._follower.ready):
            self._give_up_leaving("It didn't leave the dock. Check the camera and connection.")
            return
        if self._status == STATUS_REMOTE:
            if not self.robot.held:
                self._quiet_suction(verify=True)
                if time.monotonic() >= self._leaving_by:
                    self._give_up_leaving("Timed out before leaving the dock.")
                    return
            self._move({FORWARD: 1.0})
        if now < self._next_look:
            return
        self._next_look = now + 0.3
        status, self.battery, charging, level = self.robot.get(
            STATUS, BATTERY, CHARGING, VOLUME, timeout=0.25, tries=1
        )
        self.volume = self._level(level)
        if (status, charging) != (self._status, self._charging):
            self._status, self._charging = status, charging
            self.log.add("status", value=status, charging=self._charging)
        if (status not in DOCKED | {STATUS_REMOTE} or charging is None
                or (self.mode and not self._can_hunt()) or (self.robot.held and status != STATUS_REMOTE)):
            self._give_up_leaving("It didn't leave the dock. Check battery and status.")
            return
        off = self._charging not in (1, None) and status == STATUS_REMOTE
        self._clear_since = (self._clear_since or now) if off else 0.0
        if off and now - self._clear_since >= CLEAR_OF_DOCK:
            self._leaving_by = 0.0
            self._left_dock = True
            self.log.add("left dock", status=status)
            if not self.mode:
                self.driving = True
                self.message = "Driving."
            elif self.stop():
                self.mode = ""
                self._start_hunt(now)  # which checks everything again, now off the dock
            else:
                self.end_own_moves()

    def _give_up_leaving(self, why: str) -> None:
        self._wait_for_release = True
        self.end_own_moves()
        if self.stop():
            self.message = why

    def _start(self, wanted: dict[Button, float]) -> None:
        self._home_by = 0.0
        if self._taking_over_by and time.monotonic() < self._next_look:
            return
        status, charging = self.robot.get(STATUS, CHARGING, timeout=0.3, tries=1)
        docked = charging == 1 and status in DOCKED
        if docked and FORWARD in wanted and not self.mode:
            self._leave_dock()
            return
        if status in STATUSES_GOING_HOME:
            if self.mode:
                self.end_own_moves()
                self.message = "Returning to dock."
                return
            if not self._taking_over_by:
                self.robot.stop_task()
                self.log.add("stop going home")
                self._taking_over_by = time.monotonic() + 5
            elif time.monotonic() > self._taking_over_by:
                raise RobotError("Could not take over from docking.")
            self._next_look = time.monotonic() + 0.25
            return
        self._taking_over_by = 0
        # Off the dock it may still say for a while that it's charged.
        if charging in (1, None) or status not in (READY | DOCKED if self._left_dock else READY):
            if status in STATUSES_STATION_BUSY:
                self.message = STATION_BUSY
            elif docked:
                self.message = "It's on the dock. Drive forward to leave it first."
            else:
                self.message = f"Put it on open floor, off the dock, and try again (status {status})."
            self._wait_for_release = True
            self.end_own_moves()
            return
        self._quiet_suction()
        self.driving = True
        self.robot.enter_remote()
        self._entering_by = time.monotonic() + 5
        self._next_look = 0.0
        self._watch_remote()

    def _watch_remote(self) -> None:
        # Return to the input loop between polls so Stop can cancel a slow switch.
        if time.monotonic() >= self._entering_by:
            raise RobotError("It didn't switch to remote control.")
        if time.monotonic() < self._next_look:
            return
        self._next_look = time.monotonic() + 0.25
        if self.robot.get(STATUS, timeout=0.3, tries=1)[0] == STATUS_REMOTE:
            self._entering_by = 0
            self._quiet_suction(verify=True)
            self._next_look = 0.0
            self.log.add("remote")
            if not self._turning_around:
                self.message = "Driving."

    def _move(self, wanted: dict[Button, float]) -> None:
        now = time.monotonic()
        self._since = {button: self._since.get(button, now) for button in wanted}
        active = [
            b
            for b, strength in wanted.items()
            if strength > FULL or (now - self._since[b]) % BURST < BURST * strength
        ]
        lifted = [b for b in self.robot.held if b not in active]
        for button in lifted:
            self.robot.lift(button)
            self.log.add("lift", button=button.name)
        pressed = [b for b in active if b not in self.robot.held]
        for button in pressed:
            self.robot.press(button)
            self._last_press = now
            self.log.add("press", button=button.name)
        if self.robot.held and not pressed and (lifted or now - self._last_press > REPEAT):
            self._press_again(self.robot.held[-1])

    def _press_again(self, button: Button) -> None:
        """Keep it moving. A lost packet doesn't matter here, the next one comes soon."""
        self._last_press = time.monotonic()
        try:
            self.robot.press(button, timeout=0.3)
            self.log.add("again", button=button.name)
        except NoAnswer:
            self.log.add("again", button=button.name, lost=True)

    def _look(self) -> None:
        self._next_look = time.monotonic() + 1
        brain = self._follower.brain if self.mode == HUNT and self._follower else None
        floor = brain.floor if brain else None
        extra = ((10, 6), (10, 4)) if floor else ()
        status, self.battery, charging, level, *position = self.robot.get(
            STATUS, BATTERY, CHARGING, VOLUME, *extra, timeout=0.25, tries=1
        )
        self.volume = self._level(level)
        self._charging = charging
        self._left_dock = self._left_dock and charging != 1
        if floor and len(position) == 2:
            floor.observe(time.monotonic(), *position, brain.heading_degrees)
        if status != self._status:
            self._status = status
            self.log.add("status", value=status, charging=charging)
        if self._home_by:
            self._watch_way_home(status, charging)
        if self.mode and (not self._can_hunt() or charging == 1):
            self.end_own_moves()
            self.message = "The hunt ended for low battery, docking or missing status."
            if status in STATUSES_GOING_HOME:
                self.driving = False
            else:
                self.stop()
            return
        if self.driving and status != STATUS_REMOTE:
            if self.robot.held:
                raise RobotError(f"It left remote control by itself (status {status}).")
            self.driving = False  # it does this after about 20 s of standing still
            self.message = "Ready."


class Window:
    def __init__(self, with_picture: bool, log: Log) -> None:
        self._log = log
        self._forward = False
        sdl3.SDL_SetHint(b"SDL_JOYSTICK_HIDAPI_STEAM", b"1")
        if not sdl3.SDL_Init(sdl3.SDL_INIT_VIDEO | sdl3.SDL_INIT_GAMEPAD):
            raise RuntimeError(sdl3.SDL_GetError().decode())
        top = PICTURE_HEIGHT if with_picture else 0
        self.security_rect = sdl3.SDL_FRect(WIDTH - 224, top + 6, 212, 27)
        self.talk_rect = sdl3.SDL_FRect(WIDTH - 224, top + 83, 212, 27)
        self.stop_rect = sdl3.SDL_FRect(12, top + 208, 260, 46)
        self.security_requested = False
        height = TEXT_HEIGHT + top
        bounds = sdl3.SDL_Rect()
        scale = 1.0
        if sdl3.SDL_GetDisplayUsableBounds(sdl3.SDL_GetPrimaryDisplay(), ctypes.byref(bounds)):
            scale = min(1.0, bounds.w / WIDTH, (bounds.h - 50) / height)
        self._window = sdl3.SDL_CreateWindow(b"Dust Vader", int(WIDTH * scale), int(height * scale), 0)
        self._renderer = sdl3.SDL_CreateRenderer(self._window, None)
        if not self._renderer or not sdl3.SDL_SetRenderLogicalPresentation(
            self._renderer, WIDTH, height, sdl3.SDL_LOGICAL_PRESENTATION_LETTERBOX
        ):
            raise RuntimeError(sdl3.SDL_GetError().decode())
        sdl3.SDL_RaiseWindow(self._window)
        self._pad = None
        self._command = ""
        self._option_key = ""
        self._pull = PullBack()
        self._was_in_front = False
        self._mode = ""
        self._picture = None
        self._picture_size = (0, 0)
        self._shown: av.VideoFrame | None = None

    def closed(self) -> bool:
        event = sdl3.SDL_Event()
        while sdl3.SDL_PollEvent(ctypes.byref(event)):
            if event.type == sdl3.SDL_EVENT_QUIT:
                return True
            if event.type == sdl3.SDL_EVENT_MOUSE_BUTTON_DOWN and event.button.button == sdl3.SDL_BUTTON_LEFT:
                sdl3.SDL_ConvertEventToRenderCoordinates(self._renderer, ctypes.byref(event))
                r = self.security_rect
                if r.x <= event.button.x < r.x + r.w and r.y <= event.button.y < r.y + r.h:
                    self.security_requested = True
                    return True
                r = self.talk_rect
                if r.x <= event.button.x < r.x + r.w and r.y <= event.button.y < r.y + r.h:
                    self._option_key = "talk"
                r = self.stop_rect
                if r.x <= event.button.x < r.x + r.w and r.y <= event.button.y < r.y + r.h:
                    self._command = STOP
            if event.type == sdl3.SDL_EVENT_KEY_DOWN and not event.key.repeat:
                if event.key.scancode == sdl3.SDL_SCANCODE_F2:
                    self.security_requested = True
                    return True
                if event.key.scancode == sdl3.SDL_SCANCODE_ESCAPE:
                    return True
                if event.key.scancode == sdl3.SDL_SCANCODE_SPACE:
                    self._command = STOP
                if self._command == STOP:
                    continue
                if event.key.scancode == sdl3.SDL_SCANCODE_R:
                    self._command = HOME
                if event.key.scancode == sdl3.SDL_SCANCODE_H:
                    self._command = STOP if self._mode == HUNT else HUNT
                if event.key.scancode in OPTION_KEYS:
                    self._option_key = OPTION_KEYS[event.key.scancode]
            if event.type == sdl3.SDL_EVENT_GAMEPAD_ADDED and not self._pad:
                self._pad = sdl3.SDL_OpenGamepad(event.gdevice.which)
            if event.type == sdl3.SDL_EVENT_GAMEPAD_REMOVED and self._pad:
                sdl3.SDL_CloseGamepad(self._pad)
                self._pad = None
        return False

    def in_front(self) -> bool:
        return bool(sdl3.SDL_GetWindowFlags(self._window) & sdl3.SDL_WINDOW_INPUT_FOCUS)

    def wanted(self) -> dict[Button, float]:
        if not self.in_front():
            if self._forward:
                self._forward = False
                self._log.add("forward input", on=False, window="lost focus")
            return {}
        keys = sdl3.SDL_GetKeyboardState(None)
        wanted = {button: 1.0 for button, codes in KEYS.items() if any(keys[code] for code in codes)}
        left = (0.0, 0.0)
        if self._pad:
            left = self._axis(sdl3.SDL_GAMEPAD_AXIS_LEFTX), self._axis(sdl3.SDL_GAMEPAD_AXIS_LEFTY)
            wanted = sticks_to_buttons(left, self._axis(sdl3.SDL_GAMEPAD_AXIS_RIGHTX)) | wanted
            wanted |= {
                b: 1.0 for b, code in PAD_BUTTONS.items() if sdl3.SDL_GetGamepadButton(self._pad, code)
            }
        if (FORWARD in wanted) != self._forward:
            self._forward = not self._forward
            self._log.add("forward input", on=self._forward, stick=[round(v, 2) for v in left])
        return wanted

    def command(self) -> str:
        """What was just asked for."""
        command, self._command = self._command, ""
        if command == STOP:  # before anything else, wherever the window is
            return STOP
        was_in_front, self._was_in_front = self._was_in_front, self.in_front()
        if not self._was_in_front:
            return CANCEL if was_in_front else ""
        keys = sdl3.SDL_GetKeyboardState(None)
        pull = 1.0 if keys[sdl3.SDL_SCANCODE_DOWN] or keys[sdl3.SDL_SCANCODE_S] else 0.0
        if self._pad:
            if sdl3.SDL_GetGamepadButton(self._pad, sdl3.SDL_GAMEPAD_BUTTON_DPAD_DOWN):
                pull = 1.0
            x, y = self._axis(sdl3.SDL_GAMEPAD_AXIS_LEFTX), self._axis(sdl3.SDL_GAMEPAD_AXIS_LEFTY)
            if y > abs(x):
                pull = max(pull, y)
        return TURN_AROUND if self._pull.just_pulled(pull) else command

    def option_key(self) -> str:
        """Return the latest desktop option once."""
        key, self._option_key = self._option_key, ""
        return key

    def _axis(self, axis: int) -> float:
        return sdl3.SDL_GetGamepadAxis(self._pad, axis) / 32767

    def draw(
        self, driver: Driver, camera: Camera | None, steam: bool, page: WebPage, trouble: str = ""
    ) -> None:
        self._mode = driver.mode
        sdl3.SDL_SetRenderDrawColor(self._renderer, 28, 30, 36, 255)
        sdl3.SDL_RenderClear(self._renderer)
        if camera:
            frame, taken = camera.snapshot()
            self._draw_picture(camera, frame)
            self._draw_marks(*driver.sees(taken))

        top = PICTURE_HEIGHT if camera else 0
        name = "Vacuum 5 Pro"
        battery = "?" if driver.battery is None else driver.battery
        self._write(top, 0, f"{name}  {battery}%  {driver.moving()}  {driver.fan_status}", WHITE)
        for rect, label in (
            (self.security_rect, "Security [F2]"),
            (self.talk_rect, f"Talk {driver.talk} [B]"),
        ):
            color = (34, 88, 123)
            sdl3.SDL_SetRenderDrawColor(self._renderer, *color, 255)
            sdl3.SDL_RenderFillRect(self._renderer, ctypes.byref(rect))
            self._text(rect.x + 10, rect.y + 8, label, WHITE)
        if self.in_front() or page.in_use() or driver.message.startswith("NO ANSWER"):
            scale = min(TEXT_SCALE, 710 / (8 * max(1, min(len(driver.message), LONGEST_TEXT))))
            self._text(16, top + 42, driver.message, YELLOW, scale)
        else:
            self._write(top, 1, "Click this window to drive.", RED)
        if driver.vision_error:
            self._write(top, 2, driver.vision_error, RED)
        elif trouble:
            self._write(top, 2, trouble, RED)
        elif self._pad and steam:
            self._write(top, 2, "Steam is open, so the controller moves the mouse too.", RED)
        elif camera and not driver.mode:
            self._write(top, 2, "Press H to start Hunt.", GREY)
        else:
            self._write(top, 2, "Space to stop. Release the controls before restarting.", GREY)
        self._write(top, 3, "Forward W/Up   Turn A/D or arrows   U-turn S/Down", GREY)
        state = "on" if driver.announce else "off"
        who = driver.voices.label[:18]
        test = f"Speech {state} [N]  Test [T]" if driver.recorded_voice and camera else "Native test [T]"
        self._write(top, 4, f"Voice {who} [V]   {driver.voices.language[:10]} [L]   {test}", GREY)
        hunt = "Stop Hunt [H]" if driver.mode else "Hunt [H]"
        help_line = f"{hunt}  Return to station [R]  Close [Esc]"
        self._write(top, 5, help_line, GREY)
        if page.address:
            self._write(top, 6, f"Browser: {page.address}   Code: {page.code}", WHITE)
        else:
            self._write(top, 6, "Browser unavailable. Is the controller already open?", RED)
        stop = self.stop_rect
        sdl3.SDL_SetRenderDrawColor(self._renderer, 170, 30, 30, 255)
        sdl3.SDL_RenderFillRect(self._renderer, ctypes.byref(stop))
        self._text(stop.x + 14, stop.y + 13, "STOP [Space]", WHITE, BIG_TEXT)
        volume = "Volume ?" if driver.volume is None else f"Volume {driver.volume}%"
        self._text(stop.x + stop.w + 30, stop.y + 13, volume, YELLOW, BIG_TEXT)
        self._text(stop.x + stop.w + 30 + (len(volume) + 1) * 8 * BIG_TEXT, stop.y + 18, "PgUp PgDn", GREY)
        if driver._follower and not driver.vision_error:
            expression = driver._follower.expression if driver.mode and not driver._leaving_by else "idle"
            self._face(top + 230, expression, driver.robot.held)
        sdl3.SDL_RenderPresent(self._renderer)

    def _face(self, y: float, expression: str, held: list[Button]) -> None:
        """A pair of dashboard eyes that glance into turns and light up on a sighting."""
        now = time.monotonic()
        glance = 9 if RIGHT in held else -9 if LEFT in held else 0
        blink = now % 3.2 < 0.13
        sdl3.SDL_SetRenderDrawColor(self._renderer, 12, 18, 26, 255)
        panel = sdl3.SDL_FRect(WIDTH - 193, y - 23, 150, 48)
        sdl3.SDL_RenderFillRect(self._renderer, ctypes.byref(panel))
        sdl3.SDL_SetRenderDrawColor(self._renderer, *YELLOW, 255)
        for side in (-1, 1):
            x = WIDTH - 118 + side * 30 + glance
            height = 24
            if expression == "alert":
                height = 32
            elif expression == "search" and side * glance > 0:
                height += 6
            for dx in range(-12, 13):
                if blink:
                    upper, lower = 0, 3
                elif expression == "happy":
                    upper = abs(dx) - 6
                    lower = upper + 5
                else:
                    edge = max(0, abs(dx) - 8)
                    upper, lower = edge - height / 2, height / 2 - edge
                sdl3.SDL_RenderLine(self._renderer, x + dx, y + upper, x + dx, y + lower)

    def _draw_picture(self, camera: Camera, frame: av.VideoFrame | None) -> None:
        if not frame:
            self._write(
                PICTURE_HEIGHT // 2, 0, "Connecting camera... Close phone video or refresh access with F2.", GREY
            )
            return
        size = frame.width, frame.height
        if size != self._picture_size:
            if self._picture:
                sdl3.SDL_DestroyTexture(self._picture)
            self._picture = sdl3.SDL_CreateTexture(
                self._renderer, sdl3.SDL_PIXELFORMAT_IYUV, sdl3.SDL_TEXTUREACCESS_STREAMING, *size
            )
            self._picture_size = size
        if frame is not self._shown:
            planes = []
            for plane in frame.planes:
                planes += [ctypes.cast(plane.buffer_ptr, ctypes.POINTER(ctypes.c_uint8)), plane.line_size]
            sdl3.SDL_UpdateYUVTexture(self._picture, None, *planes)
            self._shown = frame
        area = sdl3.SDL_FRect(0, 0, WIDTH, PICTURE_HEIGHT)
        sdl3.SDL_RenderTexture(self._renderer, self._picture, None, ctypes.byref(area))
        if camera.age() > 1.5:
            band = sdl3.SDL_FRect(0, 0, WIDTH, 40)
            sdl3.SDL_RenderFillRect(self._renderer, ctypes.byref(band))
            self._write(0, 0, f"PICTURE FROZEN for {camera.age():.0f} s", RED)

    def _draw_marks(self, saw: str, marks: list[Mark]) -> None:
        for number, mark in enumerate(marks):
            color = MARK_COLORS[mark.kind]
            left, top = mark.left * WIDTH, mark.top * PICTURE_HEIGHT
            width, height = mark.right * WIDTH - left, mark.bottom * PICTURE_HEIGHT - top
            sdl3.SDL_SetRenderDrawColor(self._renderer, *color, 255)
            for inside in range(5 if mark.kind == "goal" else 2):
                edge = sdl3.SDL_FRect(left + inside, top + inside, width - 2 * inside, height - 2 * inside)
                sdl3.SDL_RenderRect(self._renderer, ctypes.byref(edge))
            self._label(
                left, top + 6 + number % 6 * LABEL_HEIGHT, mark.text, color
            )  # side by side they would overlap
        lines = textwrap.wrap(f"I see: {saw}", LONGEST_TEXT)[:2] if saw else []
        for number, line in enumerate(lines):
            self._label(0, PICTURE_HEIGHT - (len(lines) - number) * LABEL_HEIGHT, line, WHITE)

    def _label(self, left: float, top: float, text: str, color: tuple[int, int, int]) -> None:
        """Text on a dark band, so that it can be read on any picture."""
        text = text[:LONGEST_TEXT]
        width = (len(text) + 1) * 8 * TEXT_SCALE
        left = max(0.0, min(left, WIDTH - width))
        sdl3.SDL_SetRenderDrawColor(self._renderer, 28, 30, 36, 255)
        band = sdl3.SDL_FRect(left, top, width, LABEL_HEIGHT)
        sdl3.SDL_RenderFillRect(self._renderer, ctypes.byref(band))
        self._text(left + 4 * TEXT_SCALE, top + 5, text, color)

    def _write(self, top: int, row: int, text: str, color: tuple[int, int, int]) -> None:
        width = 704 if row <= 5 else WIDTH - 32
        scale = min(TEXT_SCALE, width / (8 * max(1, min(len(text), LONGEST_TEXT))))
        self._text(10 * TEXT_SCALE, top + 14 + row * 28, text, color, scale)

    def _text(
        self, left: float, top: float, text: str, color: tuple[int, int, int], scale: float = TEXT_SCALE
    ) -> None:
        sdl3.SDL_SetRenderScale(self._renderer, scale, scale)
        sdl3.SDL_SetRenderDrawColor(self._renderer, *color, 255)
        plain = "".join(
            c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)
        )  # SDL debug text supports ASCII.
        line = plain[:LONGEST_TEXT].encode("ascii", "replace")
        sdl3.SDL_RenderDebugText(self._renderer, left / scale, top / scale, line)
        sdl3.SDL_SetRenderScale(self._renderer, 1, 1)


def steam_is_open() -> bool:
    if sys.platform != "win32":
        return False
    command = ["tasklist", "/FI", "IMAGENAME eq steam.exe", "/NH"]
    listing = subprocess.run(
        command, check=False, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW
    )
    return "steam.exe" in listing.stdout.lower()


def show_error(text: str) -> None:
    sdl3.SDL_ShowSimpleMessageBox(sdl3.SDL_MESSAGEBOX_ERROR, b"Dust Vader", text.encode(), None)


def make_follower(
    camera: Camera,
    eyes: Eyes,
    say: Callable[[str], bool],
    speaking: Callable[[], bool],
    talk: Callable[[], str],
    log: Log,
) -> Follower:
    finder = Finder(camera, log)
    log.add("Detector ready", model="YOLOX-S", device=finder.model.device)
    mind = Mind(log)
    try:
        mind.start()  # warm up before anyone presses Hunt
    except Exception:
        mind.stop()
        raise
    return Follower(finder, log, Brain(mind, eyes, finder, log, say, speaking, talk))


def test_sound(voice: Voice, camera: Camera, driver: Driver) -> str:
    if blocked := driver.preview_blocked():
        return blocked
    if camera.age() > 2:
        return "Wait for the camera picture, then press T again."
    line = driver.voices.pick(SEARCH, preview=True)
    if line is None:
        return "No voice clips available. Check hunt_voice and restart."
    if not voice.test(line):
        return "Wait for the current line to finish."
    return f"Playing a sample of {driver.voices.label}."


def go_before_others() -> None:
    """Late driving and sound are worse than other programs taking a little longer."""
    if sys.platform != "win32":
        return
    windows = ctypes.WinDLL("kernel32", use_last_error=True)
    windows.GetCurrentProcess.restype = ctypes.c_void_p
    windows.SetPriorityClass.argtypes = ctypes.c_void_p, ctypes.c_ulong
    windows.SetPriorityClass(windows.GetCurrentProcess(), subprocess.ABOVE_NORMAL_PRIORITY_CLASS)


def open_security(*reason: str) -> None:
    subprocess.Popen([sys.executable, str(Path(__file__).with_name("security_panel.py")), *reason])


def main() -> None:
    try:
        robot = Robot.from_config()
    except RobotError as error:
        open_security(str(error))
        return
    except OSError:
        open_security("This PC can't reach the vacuum's network.")
        return
    except (KeyError, ValueError, TypeError):
        open_security("config.json is damaged or incomplete.")
        return
    go_before_others()
    log = Log("drive")
    try:
        camera = Camera() if Camera.is_set_up() else None
    except (OSError, KeyError, TypeError, ValueError):
        robot.close()
        open_security("Check the camera setup and go2rtc permissions.")
        return
    window = Window(with_picture=camera is not None, log=log)
    page = WebPage(robot.own_ip, camera, log)
    driver = Driver(robot, log)
    voice = Voice(camera, log) if driver.recorded_voice and camera else None

    def say(event: str) -> bool:
        if not driver.announce or not voice:
            return False
        line = driver.voices.pick(event)
        return line is not None and voice.say(line)

    def speaking() -> bool:
        return voice is not None and voice.speaking

    def talk() -> str:
        return driver.talk

    follower = depth = None
    vision_error = "" if camera else "Manual drive only. Set up camera access and go2rtc for Hunt."
    if camera:
        try:
            if Eyes.is_set_up():
                depth = Eyes(camera, log)
                log.add("Depth ready", device=depth.model.device)
            if not Finder.is_set_up():
                vision_error = "Missing yolox_s.onnx. Hunt is unavailable."
            elif not (Mind.is_set_up() and depth):
                vision_error = "Hunt needs local AI files. Press F2 and choose Install Hunt models."
            else:
                follower = make_follower(camera, depth, say, speaking, talk, log)
        except Exception as error:
            log.add("Vision setup failed", why=str(error))
            vision_error = "Vision unavailable. Check models and runtime."
    if follower:
        follower.brain.inventory = room_inventory(robot)
        from hunt.refresh_floor import refresh

        threading.Thread(target=refresh, args=(follower.brain, log), daemon=True).start()
    driver._follower = follower
    driver.vision_error = vision_error
    driver.set_volume(100)
    steam = steam_is_open()
    try:
        while not window.closed():
            keys = window.command()
            browser, sticks = page.input()
            command = STOP if STOP in (keys, browser) else keys or browser
            wanted = together(window.wanted(), sticks)
            option_key = window.option_key()
            if browser in VOICE_COMMANDS and not keys:
                option_key = option_key or browser
                command = ""
            driver.update(wanted, command)
            if command == STOP or driver.stop_unconfirmed or driver._error:
                option_key = ""
            if option_key in ("announce", "voice", "language", "talk", "source"):
                try:
                    if option_key == "source":
                        if not camera or driver.preview_blocked():
                            driver.message = "Stop with a camera connected to change voice output."
                        else:
                            use_clips = voice is None
                            settings.save(voice_output="stream" if use_clips else "native")
                            if voice:
                                voice.close()
                                voice = None
                            else:
                                voice = Voice(camera, log)
                            driver.recorded_voice = use_clips
                            driver.message = "Character voices enabled." if use_clips else "Xiaomi preview enabled."
                    elif option_key == "announce":
                        settings.save(hunt_prompts=not driver.announce)
                        driver.announce = not driver.announce
                    else:
                        driver.switch_voice(option_key)
                except OSError:
                    driver.message = "Could not apply voice settings. Check settings.json and the camera."
            elif option_key in ("louder", "quieter"):
                if driver.robot.held or driver._leaving_by or driver.mode:
                    driver.message = "Stop before changing volume."
                else:
                    driver.change_volume(10 if option_key == "louder" else -10)
            elif option_key == "test" and voice and camera:
                driver.message = test_sound(voice, camera, driver)
            elif option_key == "test":
                driver.message = driver.native_prompt(time.monotonic())
            if voice and voice.speaking:
                allowed = (
                    not driver.preview_blocked() if voice.testing else driver.mode == HUNT and driver.announce
                )
                if not allowed:
                    voice.hush()
            trouble = voice.trouble if voice else driver.prompt_error
            page.show(driver, follower is not None and not driver.vision_error and not driver.stop_unconfirmed, trouble)
            window.draw(driver, camera, steam, page, trouble)
            sdl3.SDL_Delay(8)
    except Exception as error:
        driver.stop()
        log.add("crash", kind=type(error).__name__)
        show_error("Controller error. Check that the vacuum has stopped.")
    finally:
        driver.end_own_moves()
        if window._command == STOP or page.input()[0] == STOP:
            driver.stop_fully()
        if driver.stop():
            driver.restore_suction()
        if driver.stop_unconfirmed:
            show_error(driver.message)
        page.close()
        if voice:
            voice.close()
        if follower:
            follower.brain.close()
        if camera:
            camera.close()
        robot.close()
        sdl3.SDL_Quit()
    if window.security_requested and not driver.stop_unconfirmed:
        open_security()


if __name__ == "__main__":
    LOGS.mkdir(exist_ok=True)
    # pythonw has no console, so a crash inside the GPU or video libraries would leave no trace.
    # Appended, so starting again after a crash keeps it.
    crashes = (LOGS / "crash.log").open("a", encoding="utf-8")
    crashes.write(time.strftime("started %Y-%m-%d %H:%M:%S\n"))
    crashes.flush()
    faulthandler.enable(crashes)
    main()
