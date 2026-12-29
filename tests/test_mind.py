import threading
import time
import unittest
from unittest.mock import Mock, patch

from controller.camera import Camera
from hunt import mind
from hunt.brain import Brain
from hunt.follow import Finder, Person
from hunt.mind import Mind


class ModelTests(unittest.TestCase):
    def test_request_has_image_and_required_json_fields(self):
        schema = {"person": {"type": "boolean"}}
        with patch.object(mind, "_call") as call:
            call.return_value = {"choices": [{"message": {"content": '{"person":false}'}}]}
            self.assertEqual(mind.ask(1, "test", schema, [b"abc"], 1), {"person": False})
            port, method, path, request, timeout = call.call_args.args
            self.assertEqual((port, method, path, timeout), (1, "POST", "/v1/chat/completions", 1))
            self.assertEqual(request["response_format"]["schema"]["required"], ["person"])
            content = request["messages"][0]["content"]
            self.assertEqual(content[0]["image_url"]["url"], "data:image/jpeg;base64,YWJj")
            self.assertEqual(content[1]["text"], "test")

    def test_invalid_person_answers_are_rejected(self):
        for result in ('{"person":"false"}', '{}', 'true', 'invalid'):
            with self.subTest(result=result), patch.object(mind, "_call") as call:
                call.return_value = {"choices": [{"message": {"content": result}}]}
                with self.assertRaises(ValueError):
                    mind.ask(1, "test", {"person": {"type": "boolean"}}, [], 1)

    def test_automatic_launch_falls_back_but_manual_choice_is_respected(self):
        worker = Mind(Mock())
        self.addCleanup(worker.stop)
        self.enterContext(patch.object(mind, "CUDA_RUNTIME", Mock()))
        for device, launches in (("auto", ["CUDA0", "auto"]), ("Vulkan0", ["Vulkan0"]), ("cpu", ["cpu"])):
            with (
                self.subTest(device=device),
                patch.object(mind, "model_device", return_value=device),
                patch.object(worker, "_launch") as launch,
            ):
                if device == "auto":
                    launch.side_effect = [OSError(), None]
                worker.start()
                self.assertEqual([entry.args[0] for entry in launch.call_args_list], launches)

    def test_warmup_failure_falls_back_once_and_never_restarts_after_stop(self):
        worker = Mind(Mock())
        self.addCleanup(worker.stop)
        worker._server = Mock()
        worker._server.poll.return_value = 1
        stopped = worker._stopping
        with patch.object(worker, "_launch") as launch:
            worker._wake_up(1, stopped, fallback=True)
            launch.assert_called_once_with("auto")
            self.assertFalse(worker.ready)
            self.assertFalse(worker.failed)
            self.assertTrue(stopped.is_set())
            worker._wake_up(1, stopped, fallback=True)
            worker._wake_up(2, worker._stopping)
            self.assertTrue(worker.failed)
            launch.assert_called_once()

    def test_server_readiness_requires_a_successful_image_request(self):
        worker = Mind(Mock())
        worker._server = Mock()
        worker._server.poll.return_value = None
        stopping = Mock()
        stopping.wait.return_value = False
        stopping.is_set.return_value = False
        with patch.object(mind, "_call", side_effect=[ConnectionError(), {}]), patch.object(mind, "ask") as ask:
            worker._wake_up(1, stopping)
            self.assertTrue(worker.ready)
            self.assertTrue(ask.call_args.args[3][0].startswith(b"\xff\xd8"))
        worker.stop()
        self.assertFalse(worker.ready)


class QuestionTests(unittest.TestCase):
    def setUp(self):
        self.order = []
        self.busy, self.release = threading.Event(), threading.Event()

        def answer(port, question, *_):
            self.order.append(question)
            if question == "first scan picture":
                self.busy.set()
                self.release.wait(5)
            return {"asked": question}

        self.enterContext(patch("hunt.mind.ask", side_effect=answer))
        self.addCleanup(self.release.set)
        self.mind = Mind(Mock())
        self.addCleanup(self.mind.stop)
        self.first = self.mind.ask("first scan picture", {}, [])
        self.assertTrue(self.busy.wait(5))

    def test_detector_processes_new_frames_while_model_is_busy(self):
        camera = Camera.__new__(Camera)
        camera._closing = threading.Event()
        camera._published = threading.Condition()
        camera.frame, camera.frame_time = object(), time.monotonic()
        first = camera.frame_time
        processed = threading.Event()

        def detect(model, frame, taken, minimum):
            if taken > first:
                processed.set()
            return [Person(0, 0.1, 0.6, 0.9, taken)]

        with patch("hunt.follow.VisionModel"), patch("hunt.follow.find_people", side_effect=detect) as detection:
            finder = Finder(camera, Mock())
            stop = threading.Event()
            worker = threading.Thread(target=finder._look, args=(stop,))
            worker.start()
            try:
                until = time.monotonic() + 2
                while not detection.called and time.monotonic() < until:
                    time.sleep(0.005)
                self.assertTrue(detection.called)
                with camera._published:
                    camera.frame, camera.frame_time = object(), first + 0.05
                    camera._published.notify_all()
                self.assertTrue(processed.wait(2))
                self.assertFalse(self.first.done())
            finally:
                stop.set()
                worker.join(1)
            self.assertFalse(worker.is_alive())
            self.assertEqual(finder._candidates[0].taken, camera.frame_time)

    def test_person_check_goes_before_waiting_scan_questions(self):
        later = self.mind.ask("second scan picture", {}, [])
        person = self.mind.ask("is it a person", {}, [], urgent=True)
        self.release.set()
        self.assertEqual(person.result(5), {"asked": "is it a person"})
        self.assertEqual(later.result(5), {"asked": "second scan picture"})
        self.assertEqual(self.order, ["first scan picture", "is it a person", "second scan picture"])

    def test_shutdown_releases_worker(self):
        queued = self.mind.ask("room", {}, [])
        self.mind.stop()
        self.release.set()
        self.mind._worker.join(2)
        self.assertFalse(self.mind._worker.is_alive())
        self.assertTrue(queued.cancelled())

    def test_questions_of_an_ended_hunt_are_dropped(self):
        waiting = [self.mind.ask("second scan picture", {}, []), self.mind.ask("room", {}, [])]
        self.mind.forget()
        self.release.set()
        self.assertEqual(self.first.result(5), {"asked": "first scan picture"})  # already being answered
        self.assertTrue(all(question.cancelled() for question in waiting))
        after = self.mind.ask("next hunt", {}, [])
        self.assertEqual(after.result(5), {"asked": "next hunt"})
        self.assertEqual(self.order, ["first scan picture", "next hunt"])

    def test_given_up_question_is_skipped(self):
        given_up = self.mind.ask("too slow", {}, [])
        given_up.cancel()
        self.release.set()
        self.assertEqual(self.mind.ask("next", {}, []).result(5), {"asked": "next"})
        self.assertNotIn("too slow", self.order)


class LoadedBetweenHuntsTests(unittest.TestCase):
    def brain(self, **mind):
        return Brain(Mock(**mind), Mock(), Mock(), Mock(), Mock())

    def test_hunt_uses_the_model_loaded_at_startup(self):
        brain = self.brain(failed=False, running=True, ready=True)
        self.assertTrue(brain.prepare_model())
        brain.start()
        brain.stop()
        brain._mind.start.assert_not_called()
        brain._mind.stop.assert_not_called()
        brain._mind.forget.assert_called_once()
        brain.close()
        brain._mind.stop.assert_called_once()

    def test_hunt_restarts_a_model_that_failed_or_ended(self):
        for state in (dict(failed=True, running=True), dict(failed=False, running=False)):
            with self.subTest(**state):
                brain = self.brain(**state)
                brain.prepare_model()
                brain._mind.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
