import io
import tempfile
import threading
import unittest
import urllib.request
import wave
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

import hunt_lines
import voice
from brain import Brain
from tests.controller_fixture import drive
from follow import Follower
from hunt_lines import (
    CAUGHT,
    CHARACTERS,
    EVENTS,
    LANGUAGES,
    LOST,
    SEARCH,
    SPOTTED,
    START,
    Line,
    Script,
    every_line,
    lines,
)
from manners import Manner, manner_of
from robot import FORWARD

LINE = Line("marvin", "EN", SEARCH, 1, "[whispers] Test line.")


def pretend_recorded(folder, *whole):
    """Make empty recordings for these pairs of character and language."""
    for character, language in whole:
        for line in every_line(character, language):
            line.file.parent.mkdir(parents=True, exist_ok=True)
            line.file.touch()


class VoiceTests(unittest.TestCase):
    def test_reactions_have_priority_over_search_lines(self):
        say = Mock()
        brain = Brain(Mock(), Mock(), Mock(), Mock(), say)
        brain.start()
        brain.say(SPOTTED)
        brain.say(LOST)
        say.assert_called_once_with(SPOTTED)
        brain._spoke -= brain.manner().reaction_gap
        self.assertFalse(brain.say(SEARCH))
        self.assertTrue(brain.say(LOST))
        say.assert_called_with(LOST)

    def test_demon_can_react_at_each_catch_in_a_short_hunt(self):
        say = Mock()
        brain = Brain(Mock(), Mock(), Mock(), Mock(), say, manner=lambda: manner_of("demon"))
        brain.start()
        brain._clock = lambda: now
        for now, event in [(0, START), (18, SPOTTED), (38, CAUGHT), (75, LOST), (97, CAUGHT)]:
            self.assertTrue(brain.say(event))
            self.assertFalse(brain.say(SEARCH))
        self.assertEqual(say.call_count, 5)

    def test_rejected_speech_does_not_spend_the_cooldown(self):
        say = Mock(side_effect=[False, True])
        brain = Brain(Mock(), Mock(), Mock(), Mock(), say)
        brain.start()
        self.assertFalse(brain.say(START))
        self.assertTrue(brain.say(CAUGHT))

    def test_greets_and_sets_off_without_waiting_for_the_line(self):
        say = Mock(return_value=True)
        brain = Brain(
            Mock(ready=False), Mock(sight=None), Mock(person=None), Mock(), say, lambda: say.called
        )  # the greeting plays from then on
        brain.start()
        moves = brain.moves(Mock(degrees=0.0), lambda: 0.0, 60.0)
        self.assertIsNone(next(moves)[0])  # the model is still loading
        say.assert_called_once_with(START)
        brain._mind.ready = True
        with patch.object(brain, "_look_around", side_effect=lambda: iter([(FORWARD, 1.0)])):
            self.assertEqual(next(moves), (FORWARD, 1.0))

    def test_no_voice_preview_while_driving(self):
        with patch.object(drive.settings, "load", return_value={}):
            driver = drive.Driver(Mock(held=[FORWARD]), Mock())
        speaker = Mock()
        self.assertIn("Stop moving", drive.test_sound(speaker, Mock(), driver))
        speaker.test.assert_not_called()

    def test_chase_goes_on_while_speaking(self):
        brain = Mock(chasing=True, failed=False, faster=1.0)
        brain.manner.return_value = Manner()
        follower = Follower(
            Mock(person=Mock(taken=9.9, x=0.0, width=0.1, bottom=0.5, score=0.9)), Mock(), brain
        )
        follower.start(0.0)
        brain.speaking.return_value = True
        self.assertEqual(follower.steer(10.0, 60.0, None), FORWARD)

    def test_knows_when_it_speaks(self):
        speaker = voice.Voice(Mock(), Mock())
        playing, finish = threading.Event(), threading.Event()
        try:
            with (
                patch.object(
                    speaker, "_play", side_effect=lambda *_: (playing.set(), finish.wait(2))
                ) as play,
                patch.object(voice, "_read"),
                patch.object(Path, "exists", return_value=True),
            ):
                self.assertFalse(speaker.speaking)
                speaker.say(LINE)
                self.assertTrue(speaker.speaking)
                self.assertTrue(playing.wait(2))
                self.assertTrue(speaker.speaking)
                self.assertFalse(speaker.say(LINE))
                self.assertFalse(speaker.test(LINE))
                finish.set()
                for _ in range(100):
                    if not speaker.speaking:
                        break
                    threading.Event().wait(0.01)
                self.assertFalse(speaker.speaking)
                play.assert_called_once()
        finally:
            speaker.close()

    def test_pause_on_camera_loss(self):
        camera = Mock()
        camera.age.return_value = 2
        speaker = voice.Voice(camera, Mock())
        try:
            speaker._play("test", voice.Samples(np.zeros(800, np.int16), 8000), voice.SPEECH_FORMAT)
            self.assertTrue(speaker._paused)
            self.assertFalse(speaker.say(LINE))
            self.assertFalse(speaker.speaking)
        finally:
            speaker.close()

    def test_hush_cancels_audio_still_being_prepared(self):
        camera = Mock()
        speaker = voice.Voice(camera, Mock())
        preparing, resume = threading.Event(), threading.Event()

        def read(_):
            preparing.set()
            resume.wait(2)
            return voice.Samples(np.ones(1600, np.int16), 16000)

        try:
            with (
                patch.object(voice, "_read", side_effect=read),
                patch.object(Path, "exists", return_value=True),
            ):
                self.assertTrue(speaker.test(LINE))
                self.assertTrue(preparing.wait(2))
                speaker.hush()
                resume.set()
                for _ in range(100):
                    if not speaker.speaking:
                        break
                    threading.Event().wait(0.01)
                self.assertFalse(speaker.speaking)
                camera.play.assert_not_called()
        finally:
            resume.set()
            speaker.close()

    def test_single_opus_preview(self):
        from camera import speaker_env

        env = speaker_env()
        self.assertEqual(env["VACUUM_OPUS_MS"], "40")
        self.assertEqual(env["VACUUM_CALL_AUDIO"], "1")
        speaker = voice.Voice(Mock(), Mock())
        try:
            with patch.object(speaker, "_say") as queue:
                speaker.test(LINE)
                queue.assert_called_once_with(LINE, test=True)
        finally:
            speaker.close()

    def test_local_wave(self):
        camera = Mock()
        camera.age.return_value = 0.02
        received = []

        def read(url):
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                url, timeout=5
            ) as response:
                received.append(response.read())

        def play(url):
            threading.Thread(target=read, args=(url,), daemon=True).start()

        camera.play.side_effect = play
        speaker = voice.Voice(camera, Mock())
        try:
            values = np.full(1600, 1000, np.int16)
            speaker._play("line", voice.Samples(values, 16000), voice.SPEECH_FORMAT)
            with wave.open(io.BytesIO(received[0])) as stream:
                self.assertEqual(stream.getframerate(), 16000)
                self.assertEqual(stream.getnchannels(), 1)
                pcm = np.frombuffer(stream.readframes(stream.getnframes()), dtype="<i2")
                self.assertEqual(pcm[-1], 550)
        finally:
            speaker.close()

    def play(self, *said):
        """Let the voice say these and return the sound and the trouble, with the robot replaced."""
        speaker = voice.Voice(Mock(), Mock())
        done = threading.Event()
        try:
            with patch.object(speaker, "_play", side_effect=lambda *_: done.set()) as played:
                for line in said:
                    speaker.say(line)
                done.wait(1)
                return played.call_args, speaker.trouble
        finally:
            speaker.close()

    def test_recording_is_played(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(hunt_lines, "FOLDER", Path(folder)):
            line = lines("demon", "SL", SPOTTED)[1]
            line.file.parent.mkdir()
            with wave.open(str(line.file), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(16000)
                out.writeframes(np.full(160, 7, "<i2").tobytes())
            call, _ = self.play(line)
        self.assertEqual(call.args[0], "Poglej me. Poglej temo.")
        self.assertEqual((call.args[1].rate, list(call.args[1].values)), (16000, [7] * 160))

    def test_line_without_a_recording_is_skipped_in_any_language(self):
        with patch.object(hunt_lines, "FOLDER", Path("missing")):
            for language in LANGUAGES:
                line = lines("prahec", language, SPOTTED)[0]
                call, trouble = self.play(line)
                self.assertIsNone(call)
                self.assertIn(line.file.name, trouble)


class RecordingsCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        replaced = patch.object(hunt_lines, "FOLDER", self.folder)
        replaced.start()
        self.addCleanup(replaced.stop)


class ScriptTests(RecordingsCase):
    def test_offers_only_what_is_fully_recorded_and_keeps_preferred_language(self):
        pretend_recorded(self.folder, ("marvin", "SL"), ("marvin", "EN"), ("glados", "SL"))
        script = Script("marvin", "SL")
        seen = set()
        for _ in range(len(CHARACTERS)):
            seen.add(script.character)
            self.assertEqual(script.language, "SL")
            script.next_character()
        self.assertEqual(seen, {"marvin", "glados"})
        marvin = Script("marvin", "SL")
        marvin.next_language()
        self.assertEqual(marvin.language, "EN")

    def test_every_character_covers_every_event(self):
        every = [line for name in CHARACTERS for language in LANGUAGES for line in every_line(name, language)]
        own = [line for line in every if "razlicica" not in CHARACTERS[line.character]]
        self.assertEqual(len({line.file for line in own}), len(own))
        for name in CHARACTERS:
            for event in EVENTS:
                self.assertGreaterEqual(len(lines(name, "EN", event)), 2)
        for line in every:
            self.assertTrue(line.text)
            self.assertNotIn("[", line.text)
            self.assertLessEqual(len(line.text), 80)

    def test_does_not_repeat_itself(self):
        pretend_recorded(self.folder, ("prahec", "SL"))
        script = Script("prahec", "SL")
        for event in (SEARCH, SPOTTED, LOST):
            said = [script.pick(event) for _ in range(30)]
            self.assertTrue(all(a != b for a, b in zip(said, said[1:])))
            self.assertEqual({(line.character, line.language) for line in said}, {("prahec", "SL")})

    def test_only_offers_what_is_recorded(self):
        pretend_recorded(self.folder, ("marvin", "EN"), ("marvin", "SL"), ("glados", "EN"), ("prahec", "SL"))
        lines("demon", "EN", SEARCH)[0].file.parent.mkdir()
        lines("demon", "EN", SEARCH)[0].file.touch()  # one line isn't enough
        script = Script("marvin", "SL")
        seen = []
        for _ in range(4):
            seen.append((script.character, script.language))
            script.next_character()
        self.assertEqual(seen, [("marvin", "SL"), ("glados", "EN"), ("prahec", "SL"), ("marvin", "SL")])

    def test_version_has_its_own_recordings_and_shares_the_rest(self):
        pretend_recorded(self.folder, ("hal", "EN"), ("hal", "SL"))
        for line in every_line("hal", "EN"):
            line.file.with_stem(line.file.stem + "-v2").touch()
        self.assertEqual(lines("hal", "EN", SPOTTED)[0].file.name, "hal-en-spotted-1.wav")
        self.assertEqual(lines("hal9001", "EN", SPOTTED)[0].file.name, "hal-en-spotted-1-v2.wav")
        self.assertEqual(lines("hal9001", "SL", SPOTTED)[0].file.name, "hal-sl-spotted-1.wav")
        self.assertEqual(hunt_lines.recorded("hal9001"), ["EN", "SL"])

    def test_language_never_changes_the_character(self):
        pretend_recorded(self.folder, ("marvin", "EN"), ("marvin", "SL"), ("prahec", "SL"))
        script = Script("prahec", "SL")
        script.next_language()
        self.assertEqual((script.character, script.language), ("prahec", "SL"))

    def test_starts_without_recordings_or_with_unknown_settings(self):
        script = Script("nobody", "DE")
        self.assertEqual((script.character, script.language), (next(iter(CHARACTERS)), "EN"))
        script.next_character()
        self.assertEqual(script.language, "EN")


class SwitchTests(RecordingsCase):
    def test_talk_button_cycles_and_persists_without_unmuting(self):
        saved = {"hunt_prompts": False}
        with (
            patch.object(drive.settings, "load", side_effect=lambda: dict(saved)),
            patch.object(drive.settings, "save", side_effect=lambda **new: saved.update(new)),
        ):
            driver = drive.Driver(Mock(held=[]), Mock())
            self.assertEqual(driver.talk, "Normal")
            for expected in ("Chatty", "Quiet", "Normal"):
                driver.switch_voice("talk")
                driver = drive.Driver(Mock(held=[]), Mock())
                self.assertEqual(driver.talk, expected)
                self.assertFalse(driver.announce)

    def test_choice_is_kept(self):
        pretend_recorded(self.folder, ("marvin", "EN"), ("marvin", "SL"), ("prahec", "EN"), ("prahec", "SL"))
        saved = {}
        with (
            patch.object(drive.settings, "load", side_effect=lambda: dict(saved)),
            patch.object(drive.settings, "save", side_effect=lambda **new: saved.update(new)),
        ):
            driver = drive.Driver(Mock(held=[]), Mock())
            self.assertEqual((driver.script.character, driver.script.language), ("marvin", "EN"))
            driver.switch_voice("character")
            driver.switch_voice("language")
            again = drive.Driver(Mock(held=[]), Mock()).script
        self.assertEqual((again.character, again.language), ("prahec", "SL"))


if __name__ == "__main__":
    unittest.main()
