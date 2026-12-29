import io
import tempfile
import threading
import unittest
import urllib.request
import wave
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from controller.robot import FORWARD
from hunt.brain import Brain
from hunt.follow import Follower
from speech import hunt_lines, voice
from speech.hunt_lines import (
    CAUGHT,
    EVENTS,
    GAPS,
    LOST,
    SEARCH,
    SPOTTED,
    START,
    VoicePacks,
)
from tests.controller_fixture import drive

LINE = Path("search-1.wav")


def pretend_recorded(folder, *packs):
    for name, language in packs:
        base = folder / name / language
        base.mkdir(parents=True, exist_ok=True)
        for event in EVENTS:
            for n in (1, 2):
                (base / f"{event}-{n}.wav").touch()


class VoiceTests(unittest.TestCase):
    def test_reactions_have_priority_over_search_lines(self):
        say = Mock()
        brain = Brain(Mock(), Mock(), Mock(), Mock(), say)
        brain.start()
        brain.say(SPOTTED)
        brain.say(LOST)
        say.assert_called_once_with(SPOTTED)
        brain._spoke -= GAPS["Normal"][1]
        self.assertFalse(brain.say(SEARCH))
        self.assertTrue(brain.say(LOST))
        say.assert_called_with(LOST)

    def test_can_react_at_each_catch_in_a_short_hunt(self):
        say = Mock()
        brain = Brain(Mock(), Mock(), Mock(), Mock(), say)
        brain.start()
        for now, event in [(0, START), (18, SPOTTED), (38, CAUGHT), (75, LOST), (97, CAUGHT)]:
            brain._clock = Mock(return_value=now)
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
        from controller.camera import speaker_env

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
            line = Path(folder) / "spotted-2.wav"
            with wave.open(str(line), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(16000)
                out.writeframes(np.full(160, 7, "<i2").tobytes())
            call, _ = self.play(line)
        self.assertEqual(call.args[0], "spotted-2.wav")
        self.assertEqual((call.args[1].rate, list(call.args[1].values)), (16000, [7] * 160))

    def test_missing_clip_is_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            line = Path(folder) / "lost-1.wav"
            call, trouble = self.play(line)
            self.assertIsNone(call)
            self.assertIn(line.name, trouble)


class RecordingsCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        replaced = patch.object(hunt_lines, "FOLDER", self.folder)
        replaced.start()
        self.addCleanup(replaced.stop)


class PackTests(RecordingsCase):
    def test_custom_folder_names_and_preferred_language(self):
        pretend_recorded(self.folder, ("Ocean", "it-IT"), ("Ocean", "ja"), ("River", "ja"))
        packs = VoicePacks("Ocean", "it-IT")
        packs.next_voice()
        self.assertEqual((packs.voice, packs.language), ("River", "ja"))
        packs.next_voice()
        self.assertEqual((packs.voice, packs.language), ("Ocean", "it-IT"))
        packs.next_language()
        self.assertEqual(packs.language, "ja")

    def test_single_clip_and_missing_events(self):
        folder = self.folder / "Sky" / "French"
        folder.mkdir(parents=True)
        for name in ("lost-3.wav", "lost-4.txt", "invalid-1.wav", "start.wav"):
            (folder / name).touch()
        packs = VoicePacks()
        self.assertEqual(packs.pick(LOST), folder / "lost-3.wav")
        self.assertEqual(packs.pick(LOST), folder / "lost-3.wav")
        self.assertIsNone(packs.pick(SEARCH))
        self.assertEqual(packs.pick(SEARCH, preview=True), folder / "lost-3.wav")

    def test_no_immediate_repeats(self):
        pretend_recorded(self.folder, ("dusty", "SL"))
        packs = VoicePacks()
        for event in EVENTS:
            said = [packs.pick(event) for _ in range(10)]
            self.assertTrue(all(a != b for a, b in zip(said, said[1:])))

    def test_voice_packs_are_independent_and_old_choices_load(self):
        pretend_recorded(self.folder, ("hal9000", "SL"), ("hal9001", "EN"), ("dusty", "SL"))
        self.assertEqual(VoicePacks("prahec").voice, "dusty")
        self.assertEqual(VoicePacks("hal").voice, "hal9000")
        second = VoicePacks("hal9001", "SL")
        self.assertEqual(second.language, "EN")
        self.assertEqual(second.pick(START).parent, self.folder / "hal9001" / "EN")

    def test_empty_library_is_silent(self):
        packs = VoicePacks("missing", "ZZ")
        packs.next_language()
        packs.next_voice()
        self.assertIsNone(packs.pick(START, preview=True))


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
        pretend_recorded(self.folder, ("marvin", "EN"), ("marvin", "SL"), ("sky", "EN"), ("sky", "SL"))
        saved = {}
        with (
            patch.object(drive.settings, "load", side_effect=lambda: dict(saved)),
            patch.object(drive.settings, "save", side_effect=lambda **new: saved.update(new)),
        ):
            driver = drive.Driver(Mock(held=[]), Mock())
            self.assertEqual((driver.voices.voice, driver.voices.language), ("marvin", "EN"))
            driver.switch_voice("voice")
            driver.switch_voice("language")
            again = drive.Driver(Mock(held=[]), Mock()).voices
        self.assertEqual((again.voice, again.language), ("sky", "SL"))


if __name__ == "__main__":
    unittest.main()
