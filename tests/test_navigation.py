"""Offline tests. No camera, model server, robot socket or configuration needed."""

import unittest
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock, patch

import av
import numpy as np

from brain import Brain, Door, PersonCheck, Place, View, Way
from eyes import SIZE, distances, opening
from follow import POSSIBLE, Finder, Follower, Person, choose, find_people, repeated_detections
from hunt_lines import CAUGHT, LOST, SEARCH, START
from manners import manner_of
from robot import FORWARD, LEFT, RIGHT


def answer(value):
    future = Future()
    future.set_result(value)
    return future


def finish(value):
    yield from ()
    return value


def result(gen):
    for _ in range(500):
        try:
            next(gen)
        except StopIteration as end:
            return end.value
    raise AssertionError("generator did not stop")


class Navigation(unittest.TestCase):
    def setUp(self):
        self.t = 10.0
        self.finder = Mock(person=None)
        self.mind = Mock(ready=True, failed=False)
        self.log = Mock()
        self.eyes = Mock()
        self.sight = SimpleNamespace(
            free={0: 2.0}, taken=self.t, change=5, frame=None, ahead=np.ones(SIZE[::-1])
        )
        self.eyes.sight = self.sight
        self.b = Brain(self.mind, self.eyes, self.finder, self.log, Mock())
        self.f = Follower(self.finder, self.log, self.b)
        self.f.start(9)
        self.b._clock = lambda: self.t
        self.b._turn_speed = 52.0
        self.b._heading = self.f._heading
        self.crop = self.enterContext(patch("brain._close_up", return_value=b"frame"))
        self.full_frame = self.enterContext(patch("brain.jpeg", return_value=b"full"))

    def person(self, width=0.1):
        self.finder.person = Person(0, width, 0.55, 0.78, self.t)

    def test_letterbox_predictions_cannot_trigger_a_chase(self):
        frame = av.VideoFrame(640, 360, "bgr24")
        model = Mock()
        output = np.zeros((8400, 85), np.float32)
        output[60 * 80 + 40, 4:6] = 0.95
        model.infer.return_value = output
        self.assertEqual(find_people(model, frame, 10), [])

    def test_rejected_chair_does_not_hide_second_person(self):
        with patch("follow.VisionModel"):
            finder = Finder(Mock(), self.log)
        finder._hunt = self.b
        chair = Person(0, 0.45, 0.8, 0.85, self.t)
        human = Person(0.9, 0.15, 0.6, 0.8, self.t)
        finder._candidates = [chair, human]
        self.assertIs(finder.person, chair)
        self.b._leave_alone(0)
        self.assertIs(finder.person, human)

    def test_zero_depth_is_not_open_floor(self):
        frame = av.VideoFrame(*SIZE, "rgb24")
        model = Mock()
        model.infer.return_value = np.zeros(SIZE[::-1], np.float32)
        with self.assertRaises(ValueError):
            distances(model, frame)

    def test_future_or_invalid_depth_cannot_authorize_motion(self):
        for stamp, clearance in ((11, 2), (10, float("inf")), (10, float("nan"))):
            self.sight.taken = stamp
            self.sight.free = {0: clearance}
            self.assertFalse(self.b.clear_ahead(self.t))
            self.assertFalse(self.b.room_to_approach(self.t))

    def test_route_turn_yields_to_person_before_room_answer(self):
        self.setup_route()
        self.b._ways = lambda *_: finish([Way(90, 2, "hall", "right", False, (2, 0))])
        naming = Future()
        checking = Future()
        self.mind.ask.side_effect = [naming, checking]
        moves = self.b._go_somewhere()
        self.assertIs(next(moves)[0], RIGHT)
        self.t = self.sight.taken = self.t + 0.1
        self.person()
        self.assertIsNone(next(moves)[0])
        checking.set_result({"person": True})
        result(moves)
        self.assertTrue(naming.cancelled())
        self.assertIsNotNone(self.b._found)

    def test_repeat_room_skips_description_request(self):
        self.setup_route()
        self.b.search.names = {1: "hall", 2: "kitchen"}
        self.b.search.scan("hall")
        self.b._go_through = Mock(return_value=finish((1, "went through it")))
        result(self.b._go_somewhere())
        self.mind.ask.assert_not_called()
        self.b._go_through.assert_called_once()

    def test_malformed_model_answers_and_cancellation(self):
        invalid = [{"box": [100, 200], "behind": "gap"}, None, {"box": "bad"}]
        views = [View(self.sight, 60 * i, answer({"ways": invalid})) for i in range(6)]
        ways = result(self.b._ways(Place(0, 0, 0), views))
        self.assertTrue(ways)
        self.assertFalse(any(w.goal for w in ways))
        cancelled = Future()
        cancelled.cancel()
        for reply in (answer({"room": 1}), cancelled, answer({"room": "other", "see": []})):
            self.assertIsNone(result(self.b._think(reply, self.t)))
        for _ in range(2):
            self.b._asking = PersonCheck(0, self.t, answer({"person": "false"}))
            self.assertIsNone(self.b._recognise())
        self.assertTrue(self.b.failed)
        self.assertFalse(self.b._no_person)

    def test_blocked_direction_never_waits_for_model_or_adds_side_door(self):
        self.sight.free = {0: 0.3}
        views = [View(self.sight, 60 * i, Future()) for i in range(6)]
        self.assertEqual(result(self.b._ways(Place(0, 0, 0), views)), [])
        self.assertTrue(all(v.ways_out.cancelled() for v in views))
        self.assertFalse(self.b._doors)

    def test_chair_class_beats_person_on_same_anchor(self):
        frame = av.VideoFrame.from_ndarray(np.zeros((234, 416, 3), np.uint8), format="bgr24")
        output = np.zeros((8400, 85), np.float32)
        output[0, 4:6] = [0.95, 0.8]
        output[0, 5 + 56] = 0.91
        model = Mock()
        model.infer.return_value = output
        self.assertEqual(find_people(model, frame, 10), [])

    def test_stationary_false_catch_releases_and_resumes_search(self):
        self.b.chasing = True
        self.b._did.append("started")
        self.b._go_somewhere = Mock(side_effect=lambda: iter([(RIGHT, 0.1)]))
        for i in range(181):
            self.t = self.sight.taken = 10 + i / 10
            self.person(0.45)
            self.assertIsNone(self.f.steer(self.t, 52, None))
        self.assertFalse(self.b.chasing)
        self.assertIsNone(self.b.last_person)
        self.assertIs(self.f.steer(28.1, 52, None), RIGHT)
        self.mind.ask.assert_not_called()
        self.b._go_somewhere.assert_called_once()

    def test_persistent_low_score_track_expires_early_despite_jitter(self):
        self.b.chasing = True
        for i in range(61):
            self.t = self.sight.taken = 10 + i / 10
            self.finder.person = Person(-0.12, 0.5 + (i % 3) * 0.005, 0.8, 0.25, self.t)
            self.assertIsNone(self.f.steer(self.t, 52, None))
        self.assertFalse(self.b.chasing)
        self.assertTrue(self.b._leaves_alone(0))

    def test_repeat_rejections_expire_or_end_on_change_of_viewpoint(self):
        self.b._leave_alone(355)
        self.t += 8
        self.b._leave_alone(5)
        self.t += 12
        self.assertTrue(self.b._leaves_alone(2))
        self.assertFalse(self.b._leaves_alone(65))
        self.b._x = 1
        self.assertFalse(self.b._leaves_alone(2))
        self.b._x = 0
        self.t += 35
        self.assertFalse(self.b._leaves_alone(2))

    def test_repeated_blocked_target_does_not_detour_forever(self):
        for t in (10, 22):
            self.t = t
            self.b.chasing = True
            self.b.cant_get_to(t, 0, 0.2)
        self.assertIsNone(self.b._behind)
        self.assertTrue(self.b._leaves_alone(0))

    def test_prediction_is_bounded_and_does_not_drive(self):
        self.b.remember_direction(10, 80, 0.15, 90)
        self.assertEqual(self.b.last_person, 80)
        self.assertAlmostEqual(self.b._predicted_bearing(), 115)
        self.t += 36
        self.assertIsNone(self.b._predicted_bearing())
        self.assertIsNone(self.b._going_to)

    def test_lost_target_scan_looks_toward_motion_without_advancing(self):
        self.b.remember_direction(self.t, 0, 0.15, -32)
        moves = self.patrol(self.b._scan_last_sighting(0))
        self.assertIn(LEFT, moves)
        self.assertNotIn(FORWARD, moves)
        self.assertNotIn(RIGHT, moves)

    def test_confirmed_sighting_interrupts_predictive_turn(self):
        self.b.remember_direction(self.t, 0, 0.15, 30)
        self.mind.ask.return_value = answer({"person": True})
        moves = self.patrol(self.b._scan_last_sighting(0), lambda _: self.person())
        self.assertIsNotNone(self.b._found)
        self.assertEqual(set(moves), {None})

    def test_weak_close_target_needs_both_views(self):
        for i, confirmed in enumerate((True, False)):
            self.t += 0.2
            self.finder.person = Person(0, 0.5, 0.8, 0.28, self.t)
            self.mind.ask.return_value = answer({"person": confirmed})
            self.assertIsNone(self.b._recognise())
            self.assertIsNone(self.b._recognise())
            self.assertEqual(self.mind.ask.call_count, i + 1)
        self.assertTrue(self.b._leaves_alone(0))

    def test_one_frame_one_check_even_after_turn_history_rolls_over(self):
        self.person()
        self.mind.ask.return_value = answer({"person": False})
        for n in range(810):
            self.t = 10 + n / 64
            self.b._heading.count(self.t, RIGHT, 50)
            self.finder.person = choose([], self.finder.person)
            self.b._recognise()
        self.assertEqual(self.mind.ask.call_count, 1)
        self.assertIs(self.mind.ask.call_args.kwargs["urgent"], True)  # before scan questions waiting
        self.assertIsNone(self.b._asking)
        self.assertFalse(self.b._no_person)

    def test_stationary_weak_detection_needs_two_frames_and_confirmation(self):
        frame = av.VideoFrame.from_ndarray(np.zeros((234, 416, 3), np.uint8), format="bgr24")
        # One plausible person at the centre, below the single-frame threshold.
        output = np.zeros((8400, 85), np.float32)
        output[22 * 80 + 40, 2:6] = [np.log(8), np.log(23), 0.6, 0.5]
        model = Mock()
        model.infer.return_value = output
        self.assertEqual(find_people(model, frame, 10), [])
        self.assertEqual(model.infer.call_args.args[0].shape, (1, 3, 640, 640))
        first = find_people(model, frame, 10, POSSIBLE)
        self.assertEqual(len(first), 1)
        self.assertFalse(repeated_detections(first, []))
        self.assertFalse(repeated_detections(first, first))
        self.mind.ask.return_value = answer({"person": True})
        previous = first
        self.sight.change = 0.0
        for i in range(1, 4):
            self.t = self.sight.taken = 10 + i * 0.1
            current = find_people(model, frame, self.t, POSSIBLE)
            self.finder.person = choose(repeated_detections(current, previous), self.finder.person)
            previous = current
            button = self.f.steer(self.t, 52, None)
            self.assertIs(button, None if i == 1 else FORWARD)
        self.mind.ask.assert_called_once()
        self.assertTrue(self.b.chasing)

    def test_weak_detections_cannot_match_unrelated_or_old_shapes(self):
        weak = Person(0, 0.1, 0.7, 0.30, 10.1)
        before = weak._replace(taken=10)
        for old in (
            before._replace(x=0.5),
            before._replace(width=0.25),
            before._replace(bottom=0.4),
            before._replace(taken=9),
            before._replace(likely=False),
        ):
            self.assertFalse(repeated_detections([weak], [old]))
        strong = weak._replace(score=0.8, x=0.7, width=0.07)
        self.assertIs(choose(repeated_detections([weak, strong], [before]), None), strong)

    def test_two_views_before_dismissing_a_stationary_person(self):
        self.mind.ask.side_effect = [answer({"person": False}), answer({"person": True})]
        self.person()
        self.assertIsNone(self.f.steer(10, 52, None))
        self.assertIsNone(self.f.steer(10.1, 52, None))
        self.assertIsNone(self.f.steer(10.2, 52, None))
        self.assertEqual(self.mind.ask.call_count, 1)
        self.t = self.sight.taken = 10.4
        self.person()
        self.assertIsNone(self.f.steer(self.t, 52, None))
        self.assertEqual(self.b.marks(self.t)[0].text, "checking again")
        self.crop.assert_called_once()
        self.full_frame.assert_called_once_with(self.finder.person.frame)
        self.assertEqual([call.args[2] for call in self.mind.ask.call_args_list], [[b"frame"], [b"full"]])
        self.assertIs(self.f.steer(10.5, 52, None), FORWARD)
        self.assertTrue(self.b.chasing)
        self.assertFalse(self.b._no_person)

    def test_two_negatives_only_suppress_that_direction_briefly(self):
        self.mind.ask.return_value = answer({"person": False})
        for t in (10, 10.4):
            self.t = t
            self.person()
            self.assertIsNone(self.b._recognise())
            self.assertIsNone(self.b._recognise())
        self.assertEqual(self.mind.ask.call_count, 2)
        self.assertTrue(self.b._leaves_alone(0))
        self.assertFalse(self.b._leaves_alone(20))
        self.t += 5.1
        self.assertFalse(self.b._leaves_alone(0))

    def test_second_check_error_does_not_veto_or_confirm(self):
        failure = Future()
        failure.set_exception(TimeoutError())
        self.mind.ask.side_effect = [answer({"person": False}), failure]
        for t in (10, 10.5):
            self.t = t
            self.person()
            self.assertIsNone(self.b._recognise())
            self.assertIsNone(self.b._recognise())
        self.assertFalse(self.b._no_person)
        self.assertIsNone(self.b._asking)

    def test_search_drive_cannot_outlast_its_timer_or_skip_a_pending_recheck(self):
        second = Future()
        self.mind.ask.side_effect = [answer({"person": False}), second]
        moves = self.b._drive(longest=0.15)
        self.assertIs(next(moves)[0], FORWARD)
        for t in (10.1, 10.2, 10.3, 10.4):
            self.t = self.sight.taken = t
            self.person()
            self.assertIsNone(next(moves)[0])
        second.set_result({"person": True})
        metres, why = result(moves)
        self.assertLess(metres, 0.05)
        self.assertEqual(why, "then saw a person")
        self.assertEqual(self.b._found, 0)

    def test_first_check_after_model_warmup_ignores_stale_person(self):
        self.person()
        self.t += 2.5
        self.b._recognise()
        self.mind.ask.assert_not_called()

    def test_failed_check_does_not_veto_real_person(self):
        self.person()
        failed = Future()
        failed.set_exception(TimeoutError())
        self.mind.ask.return_value = failed
        self.b._recognise()
        self.b._recognise()
        self.t += 0.2
        self.person()
        self.assertIsNotNone(self.b._someone(0))

    def test_delayed_confirmation_does_not_start_blind_drive(self):
        self.person()
        self.t += 2
        self.b._settle = lambda: iter(())
        for button, seconds in self.b._go_after(0):
            self.assertIsNone(button)
            self.t += seconds
            self.sight.taken = self.t

    def test_stay_close_and_resume_after_long_wait(self):
        self.b.chasing = True
        for i in range(90):
            self.t = self.sight.taken = 10 + i / 10
            self.person(0.42)
            self.assertIsNone(self.f.steer(self.t, 52, None))
        self.assertTrue(self.b.chasing)
        self.t = self.sight.taken = 19
        self.person()
        self.assertEqual(self.f.steer(self.t, 52, None), FORWARD)
        self.assertIsNone(self.f.steer(21, 52, FORWARD))
        self.assertTrue(self.b.chasing)
        self.assertIsNone(self.b.last_person)
        self.t = self.sight.taken = 21.1
        self.person()
        self.assertIs(self.f.steer(self.t, 52, None), FORWARD)
        self.mind.ask.assert_not_called()

    def test_memory_never_extends_forward_motion_or_claims_a_catch(self):
        self.b.chasing = True
        self.person()
        self.assertIs(self.f.steer(10, 52, None), FORWARD)
        for t in (10.5, 11.3, 12, 12.9):
            self.sight.taken = t
            self.assertIsNone(self.f.steer(t, 52, FORWARD if t == 10.5 else None))
            self.assertTrue(self.b.chasing)
            self.assertFalse(self.f._caught)
        self.assertIsNone(self.f.steer(13, 52, None))
        self.assertFalse(self.b.chasing)
        self.assertEqual(self.b.last_person, 0)

    def test_brief_occlusion_ignores_distant_bystander(self):
        self.person()
        old = self.finder.person
        other = old._replace(x=0.9, taken=10.2)
        self.assertEqual(choose([other], old), old)
        self.assertEqual(choose([other._replace(taken=12.5)], old, chasing=True), old)
        near = old._replace(x=0.1, taken=10.3)
        self.assertEqual(choose([other, near], old), near)

    def test_hunt_after_timeout_and_no_progress(self):
        self.setup_route()
        self.b._did.append("searched")
        self.b.search.idle = 9
        self.t = self.sight.taken = 1000
        self.assertIsNone(self.f.steer(self.t, 52, None))
        self.assertFalse(self.f.gave_up)
        self.assertFalse(self.b.search.done)
        self.assertEqual(self.b.search.idle, 0)
        self.b._say.assert_called_once_with(SEARCH)

    def test_scout_before_panorama_stops_for_person_and_hands_off_silently(self):
        self.b.manner = lambda: manner_of("glados")
        self.assertIs(self.f.steer(self.t, 52, None), FORWARD)
        check = Future()
        self.mind.ask.return_value = check
        for i in range(1, 12):
            self.t = self.sight.taken = 10 + i * 0.1
            self.person()
            self.assertIsNone(self.f.steer(self.t, 52, FORWARD if i == 1 else None))
        check.set_result({"person": True})
        self.t = self.sight.taken = 11.2
        self.person()
        self.assertIs(self.f.steer(self.t, 52, None), FORWARD)
        self.assertTrue(self.b.chasing)
        self.b._say.assert_called_once_with(START)  # the greeting, but no line on starting the chase

    def test_scout_stops_on_stale_depth_or_obstacle_and_respects_map_exclusions(self):
        self.b.floor = Mock(excluded=[(0, 0, 1, 1)])
        self.assertEqual(list(self.b._scout()), [])
        self.b.floor = None
        for age, clearance in ((0.3, 2), (0, 0.6)):
            self.sight.taken, self.sight.free[0] = self.t, 2
            moves = self.b._scout()
            self.assertIs(next(moves)[0], FORWARD)
            self.t += 0.1
            self.sight.taken, self.sight.free[0] = self.t - age, clearance
            self.assertEqual(list(moves), [])

    def test_last_heading_searched_before_another_scan(self):
        self.b._did.append("chased")
        self.b.last_person = 0
        held = None
        for i in range(54):
            self.t = self.sight.taken = 10 + i * 0.1
            held = self.f.steer(self.t, 52, held)
            self.assertIsNone(held)
            if self.b._say.called:
                break
        self.assertEqual(self.b._y, 0)
        self.b._say.assert_called_once_with(LOST)

    def test_panorama_pauses_on_sighting_until_confirmed(self):
        self.b._settle = lambda: iter(())
        check = Future()
        self.mind.ask.side_effect = [answer({"ways": []}), check]
        with patch("brain.strip"):
            scan = self.b._look_around()
            self.assertIs(next(scan)[0], RIGHT)
            self.person()
            self.assertIsNone(next(scan)[0])
            self.assertIsNone(next(scan)[0])
            check.set_result({"person": True})
            self.assertEqual(result(scan), [])
            self.assertEqual(self.b._found, 0)

    def test_panorama_keeps_six_views_but_only_queries_open_directions(self):
        self.b._settle = lambda: iter(())
        self.b._heading.at = Mock(side_effect=[0, 60, 120, 180, 240, 300, 360])
        with patch("brain.strip"), patch("brain.still_to_turn", side_effect=[(60, 1), (0, 1)]):
            scan = self.b._look_around()
            for i in range(6):
                self.sight.free = {0: 2.0 if i % 2 else 0.3}
                self.assertIs(next(scan)[0], RIGHT)
                self.t = self.sight.taken = self.t + 0.1
            views = result(scan)
        self.assertEqual([v.heading for v in views], [0, 60, 120, 180, 240, 300])
        self.assertEqual(self.mind.ask.call_count, 3)
        self.assertEqual(self.log.add.call_args.kwargs["doorway_queries"], 3)

    def test_blocked_view_skips_doorway_query_but_checks_person(self):
        self.b._settle = lambda: iter(())
        self.sight.free = {0: 0.3, 5: 0.4}
        self.mind.ask.return_value = answer({"person": True})
        with patch("brain.strip"):
            scan = self.b._look_around()
            self.assertIs(next(scan)[0], RIGHT)
            self.mind.ask.assert_not_called()
            self.person()
            self.assertIsNone(next(scan)[0])
            self.assertEqual(result(scan), [])
            self.assertTrue(self.mind.ask.call_args.kwargs["urgent"])

    def test_person_interrupts_pending_doorway_results(self):
        questions = [Future() for _ in range(6)]
        views = [View(self.sight, 60 * i, question) for i, question in enumerate(questions)]
        self.mind.ask.return_value = answer({"person": True})
        self.person()
        self.assertEqual(result(self.b._ways(Place(0, 0, 0), views)), [])
        self.assertEqual(self.b._found, 0)
        self.assertTrue(all(q.cancelled() for q in questions))

    def test_room_name_wait_has_short_budget(self):
        question = Future()
        moves = self.b._think(question, self.t)
        self.assertIsNone(next(moves)[0])
        self.t += 1.6
        self.assertIsNone(result(moves))
        self.assertTrue(question.cancelled())

    def test_completed_pass_keeps_exploring(self):
        self.setup_route()
        self.b.search.names = {1: "hall"}
        self.b._think = lambda *_: finish({"room": "hall", "see": "hall"})
        self.b._go_through = Mock(return_value=finish((1, "went through it")))
        result(self.b._go_somewhere())
        self.b._go_through.assert_called_once()
        self.assertFalse(self.b.search.done)
        self.assertEqual(self.b.search.remaining, ["hall"])

    def test_freeze_stops_scan(self):
        self.b._settle = lambda: iter(())
        self.t += 1
        with patch("brain.strip"):
            self.assertIsNone(next(self.b._look_around())[0])

    def test_stalled_chase_stops_despite_clear_depth(self):
        self.b.chasing = True
        self.sight.change = 0.3
        held = None
        for i in range(20):
            self.t = self.sight.taken = 10 + i / 10
            self.person()
            held = self.f.steer(self.t, 52, held)
            if not self.b.chasing:
                break
        self.assertIsNone(held)
        self.assertIsNotNone(self.b._behind)

    def test_moving_chase_continues(self):
        self.b.chasing = True
        held = None
        for i in range(30):
            self.t = self.sight.taken = 10 + i / 10
            self.person()
            held = self.f.steer(self.t, 52, held)
            self.assertEqual(held, FORWARD)

    def play(self, interrupt=None, width=0.1):
        self.b.chasing = self.f.pounce = True
        self.b.manner = lambda: manner_of("marvin")
        held = None
        did = []
        for i in range(90):
            self.t = self.sight.taken = 10 + i * 0.05
            self.sight.free = {-10: 2, 0: 2, 10: 2}
            self.person(width)
            if i == 10 and interrupt:
                interrupt()
            held = self.f.steer(self.t, 52, held)
            did.append(held)
        return did

    def test_pounce_waits_then_moves_once_and_performs_character_gesture(self):
        did = self.play()
        self.assertNotIn(FORWARD, did[:7])
        self.assertIs(did[9], FORWARD)
        self.assertLessEqual(did.count(FORWARD), 13)
        self.assertNotIn(FORWARD, did[21:])
        self.assertIn(LEFT, did)
        self.assertIn(RIGHT, did)
        self.log.add.assert_any_call("play pounce")

    def test_close_person_gets_only_a_greeting_in_pounce(self):
        did = self.play(width=0.34)
        self.assertNotIn(FORWARD, did)
        self.assertTrue(self.f._caught)
        self.assertEqual(self.f.expression, "happy")
        self.finder.person = None
        self.t += 3.1
        self.assertIsNone(self.f.steer(self.t, 52, None))
        self.assertIsNone(self.b.last_person)
        self.assertEqual(self.f.expression, "search")

    def test_pounce_ends_immediately_on_any_lost_clearance_or_view(self):
        for change in (
            lambda: self.sight.free.update({10: 1.4}),
            lambda: self.sight.free.clear(),
            lambda: setattr(self.sight, "taken", self.t - 0.26),
            lambda: setattr(self.finder, "person", None),
            lambda: self.person(0.22),
            lambda: setattr(self.finder, "person", self.finder.person._replace(x=0.6)),
        ):
            with self.subTest(change=change):
                self.f.start(9)
                self.b._clock = lambda: self.t
                did = self.play(change)
                self.assertIs(did[9], FORWARD)
                self.assertNotIn(FORWARD, did[10:])

    def test_depth_freeze_is_not_an_obstacle_to_drive_around(self):
        self.b.chasing = True
        self.sight.taken = 8
        for i in range(35):
            self.t = 10 + i / 10
            self.person()
            self.assertIsNone(self.f.steer(self.t, 52, None))
        self.assertTrue(self.b.chasing)
        self.sight.taken = self.t
        self.assertEqual(self.f.steer(self.t, 52, None), FORWARD)

    def test_stale_depth_does_not_trigger_a_turn(self):
        self.sight.taken = 8
        self.sight.free = {0: 0.3, 20: 2}
        self.assertIsNone(next(self.b._drive())[0])

    def test_simulated_handoff_then_obstacle_and_reacquisition(self):
        self.mind.ask.return_value = answer({"person": True})
        self.b._look_around = Mock(side_effect=AssertionError("started new panorama before reacquisition"))
        held = None
        saw_detour = False
        resumed = False
        for i in range(400):
            self.t = self.sight.taken = 10 + i * 0.05
            if not saw_detour:
                self.person()
                self.sight.free = {0: 2 if i < 10 else 0.3, 20: 2}
            else:
                self.sight.free = {0: 2, 20: 2}
                if i > 205:
                    self.person()
            held = self.f.steer(self.t, 52, held)
            if i == 6:
                self.assertEqual(held, FORWARD)
            if 10 <= i < 46:
                self.assertIsNone(held)
            if self.b._behind:
                saw_detour = True
            if saw_detour and self.b.chasing and held == FORWARD:
                resumed = True
                break
        self.assertTrue(saw_detour)
        self.assertTrue(resumed)

    def test_stale_close_detection_does_not_count_as_catch(self):
        self.b.chasing = True
        self.person(0.42)
        for i in range(12):
            self.t = self.sight.taken = 10 + i / 10
            self.f.steer(self.t, 52, None)
        self.assertFalse(self.f._caught)

    def test_real_close_detection_still_counts_as_catch(self):
        self.b.chasing = True
        for i in range(12):
            self.t = self.sight.taken = 10 + i / 10
            self.person(0.42)
            self.assertIsNone(self.f.steer(self.t, 52, None))
        self.assertTrue(self.f._caught)

    def test_close_person_still_present_when_greeting_cooldown_expires(self):
        self.b.chasing = True
        self.b.say(START)
        for i in range(180):
            self.t = self.sight.taken = 10 + i / 10
            self.person(0.42)
            self.assertIsNone(self.f.steer(self.t, 52, None))
            if i < 150:
                self.b._say.assert_called_once_with(START)
        self.assertEqual([c.args[0] for c in self.b._say.call_args_list], [START, CAUGHT])

    def test_no_late_catch_line_after_person_walks_away(self):
        self.b.chasing = True
        self.b.say(START)
        for i in range(180):
            self.t = self.sight.taken = 10 + i / 10
            self.person(0.42 if i < 140 else 0.1)
            self.f.steer(self.t, 52, None)
        self.b._say.assert_called_once_with(START)

    def test_one_short_step_then_hold(self):
        self.b.chasing = True
        held = None
        moving = []
        for i in range(101):
            self.t = self.sight.taken = 10 + i * 0.05
            self.person(0.32)
            held = self.f.steer(self.t, 52, held)
            if held is FORWARD:
                moving.append(i)
        self.assertTrue(moving)
        self.assertGreaterEqual(moving[0], 12)
        self.assertLessEqual(moving[-1] - moving[0], 5)
        self.assertTrue(self.f._caught)

    def test_final_step_stops_on_obstruction_and_never_retries(self):
        self.b.chasing = True
        for i in range(35):
            self.t = self.sight.taken = 10 + i / 10
            self.sight.free[0] = 0.5 if i == 8 else 2
            self.person(0.32)
            button = self.f.steer(self.t, 52, None)
            if i == 7:
                self.assertEqual(button, FORWARD)
            if i >= 8:
                self.assertIsNone(button)

    def test_no_step_with_limited_clearance(self):
        self.b.chasing = True
        self.sight.free[0] = 0.60
        for i in range(25):
            self.t = self.sight.taken = 10 + i / 10
            self.person(0.32)
            self.assertIsNone(self.f.steer(self.t, 52, None))

    def test_blocked_chase_reacquires_after_detour(self):
        self.mind.ask.return_value = answer({"person": True})
        self.b.chasing = True
        self.sight.free = {0: 0.3}
        for i in range(24):
            self.t = self.sight.taken = 10 + i / 10
            self.person()
            self.assertIsNone(self.f.steer(self.t, 52, None))
            if not self.b.chasing:
                break
        self.assertIsNotNone(self.b._behind)
        self.finder.person = None
        self.b._go_round = lambda goal: finish((0.9, "free"))
        self.b._go_somewhere = Mock(side_effect=AssertionError("resumed room search too early"))
        self.sight.free = {0: 2}
        for i in range(8):
            self.t += 0.1
            self.sight.taken = self.t
            if i >= 4:
                self.person()
            button = self.f.steer(self.t, 52, None)
            if self.b.chasing:
                break
        self.assertEqual(button, FORWARD)

    def setup_route(self):
        self.goal = (0, 2)
        self.b._look_around = lambda: finish([1])
        self.b._ways = lambda *_: finish([Way(0, 2, "hall", "top", False, self.goal)])
        self.b._think = lambda *_: finish(None)
        self.b._settle = lambda: iter(())
        self.enterContext(patch("brain._sheet", return_value=b"sheet"))

    def patrol(self, moves, update=lambda button: None):
        """Advance the synthetic clock and integrate each stop and turn."""
        buttons = []
        for _ in range(600):
            step = next(moves, None)
            if step is None:
                return buttons
            button, seconds = step
            buttons.append(button)
            self.t += seconds
            self.sight.taken = self.t
            self.b._heading.count(self.t, button, 52)
            update(button)
        self.fail("patrol did not finish")

    def test_route_checks_side_door_once_and_resumes_with_time_to_reach_goal(self):
        self.setup_route()
        del self.b._settle
        self.b._doors = [
            Door((0.8, 1.0), "kitchen", 0.9, (0, 0)),
            Door((0.85, 1.05), "kitchen", 0.9, (0, 0)),
            Door((0, 1.4), "hall", 0.9, (0, 0)),
        ]
        did = self.patrol(self.b._go_somewhere())
        self.assertIn(FORWARD, did[: did.index(RIGHT)])
        self.assertIn(LEFT, did)
        self.assertIs(did[-1], FORWARD)
        self.assertAlmostEqual(self.b._y, 2, delta=0.1)
        self.assertAlmostEqual(self.b._x, 0, delta=0.1)
        self.assertEqual(self.b._checked_doors, [(0.8, 1.0)])
        self.assertEqual(self.b._goals, [self.goal])
        self.assertEqual(self.b.search.room, 1)
        self.log.add.assert_any_call("looked in", doorway="kitchen", found=False)

    def test_person_mid_turn_interrupts_route_without_counting_a_crossing(self):
        self.setup_route()
        self.b._doors = [Door((0.8, 0), "kitchen", 0.9, (0, 0))]
        self.mind.ask.return_value = answer({"person": True})
        did = self.patrol(self.b._go_somewhere(), lambda button: self.person() if button is RIGHT else None)
        self.assertIn(RIGHT, did)
        self.assertNotIn(FORWARD, did)
        self.assertNotIn(LEFT, did)
        self.assertIsNotNone(self.b._found)
        self.assertEqual(self.b.search.room, 0)
        self.assertEqual(self.b.search.exits[0][0].failures, 0)

    def test_waits_for_a_person_in_a_side_room_and_skips_duplicate_door(self):
        self.b._side_doors = [((-0.7, 0), "study")]
        self.mind.ask.return_value = answer({"person": True})

        def late_sighting(button):
            if self.b._checked_doors and button is None:
                self.person()

        did = self.patrol(self.b._drive(1), late_sighting)
        self.assertIn(LEFT, did)
        self.assertNotIn(RIGHT, did)
        self.assertNotIn(FORWARD, did)
        self.assertIsNotNone(self.b._found)
        self.log.add.assert_any_call("looked in", doorway="study", found=True)
        self.b._heading.degrees = 0
        self.assertIsNone(self.b._side_door())

    def test_obstruction_while_looking_in_prevents_resuming_forward(self):
        self.b._side_doors = [((0.7, 0), "study")]

        def block(button):
            if button is LEFT:
                self.sight.free[0] = 0.2

        did = self.patrol(self.b._drive(1), block)
        self.assertIn(LEFT, did)
        self.assertNotIn(FORWARD, did)

    def test_stale_depth_pauses_side_turn(self):
        moves = self.b._watch_turn(90)
        self.assertIs(next(moves)[0], RIGHT)
        self.t += 0.7
        self.assertIsNone(next(moves)[0])
        self.t += 0.5
        self.sight.taken = self.t
        self.assertIs(next(moves)[0], RIGHT)

    def test_person_interrupt_does_not_poison_doorway(self):
        self.setup_route()

        def interrupted(*args):
            self.b._found = 0
            return finish((0.2, "then saw a person"))

        self.b._drive = interrupted
        result(self.b._go_somewhere())
        self.assertEqual(self.b._blocked, [])
        self.assertEqual(self.b._goals, [])

    def test_search_line_at_a_scan_stop_plays_while_it_takes_the_route(self):
        self.setup_route()
        self.b._go_through = Mock(return_value=finish((1, "went through it")))
        self.b.speaking = Mock(side_effect=lambda: self.b._say.called)  # the line plays from then on
        result(self.b._go_somewhere())
        self.b._say.assert_called_once_with(SEARCH)
        self.b._go_through.assert_called_once()

    def test_turns_towards_the_way_while_the_room_is_named(self):
        self.setup_route()
        del self.b._think  # the real one: wait for the question asked at the end of the scan
        self.b._ways = lambda *_: finish([Way(90, 2, "hall", "right", False, (2, 0))])
        self.b.search.names = {1: "hall", 2: "kitchen"}  # the search goes on after naming this one
        naming = Future()
        self.mind.ask.return_value = naming
        self.b._go_through = Mock(return_value=finish((1, "went through it")))
        moves = self.b._go_somewhere()
        self.assertIs(next(moves)[0], RIGHT)
        self.t = self.sight.taken = self.t + 2
        self.b._heading.degrees = 90
        self.assertIsNone(next(moves)[0])  # wait for the name before driving into another room
        self.b._go_through.assert_not_called()
        naming.set_result({"room": "hall", "see": "a hallway"})
        result(moves)
        self.b._go_through.assert_called_once_with((2, 0))
        self.assertEqual(self.b.search.labels, {0: 1})

    def test_person_seen_while_the_room_is_named_cancels_the_question(self):
        self.setup_route()
        del self.b._think
        naming = Future()
        self.mind.ask.return_value = naming

        def sighting(event):
            self.b._found = 0
            yield from ()

        self.b._remark = sighting
        self.b._go_through = Mock(side_effect=AssertionError("drove away from a person"))
        result(self.b._go_somewhere())
        self.assertTrue(naming.cancelled())

    def test_pending_person_result_takes_priority_over_doorway(self):
        self.setup_route()
        self.b._asking = PersonCheck(0, self.t, answer({"person": True}))
        self.b._drive = Mock(side_effect=AssertionError("ignored confirmed sighting"))
        result(self.b._go_somewhere())
        self.assertEqual(self.b._found, 0)
        self.b._say.assert_not_called()

    def test_no_progress_does_not_repeat_same_detour(self):
        self.setup_route()
        self.b._drive = lambda *_: finish((0, "blocked"))
        self.b._go_round = Mock(side_effect=lambda *_args, **_kw: finish((0.9, "free")))
        metres, _ = result(self.b._go_through(self.goal))
        self.assertEqual(self.b._go_round.call_count, 1)
        self.assertAlmostEqual(metres, 0.9)
        self.assertEqual(self.b._goals, [])
        self.assertTrue(self.b._blocked)

    def test_reached_door_is_remembered(self):
        self.setup_route()
        self.b._y = 1.9
        self.b._drive = lambda *_: finish((0.1, "free"))
        result(self.b._go_through(self.goal))
        self.assertIn(self.goal, self.b._goals)

    def test_avoid_non_exits_keep_hall(self):
        views = []
        for i, label in enumerate(["Wooden shelves", "closed door", "Empty space", "Empty hallway", "", ""]):
            ways = [{"box": [390, 100, 610, 700], "behind": label}] if label else []
            views.append(View(self.sight, 60 * i, answer({"ways": ways})))
        ways = result(self.b._ways(Place(0, 0, 0), views))
        self.assertEqual([way.behind for way in ways if way.goal], ["Empty hallway"])
        self.assertEqual(self.b.search.plan(ways, Place(0, 0, 0), 0.6).behind, "Empty hallway")

    def test_edge_of_frame_is_not_a_wall_sample(self):
        depth = np.full(SIZE[::-1], 1.6)
        depth[:, int(0.2 * SIZE[0]) : int(0.26 * SIZE[0])] = 0.4
        self.assertAlmostEqual(opening(depth, 0, 0.2), 0.5)


if __name__ == "__main__":
    unittest.main()
