import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from controller.robot import FORWARD
from hunt.eyes import Eyes
from hunt.follow import Finder, Follower
from hunt.vision_gpu import VisionModel, adapter


def device(index, discrete):
    metadata = dict(
        Discrete=str(discrete),
        DxgiAdapterNumber=str(index),
        DxgiHighPerformanceIndex=str(index),
        Description=f"GPU {index}",
    )
    return SimpleNamespace(ep_name="DmlExecutionProvider", device=SimpleNamespace(metadata=metadata))


@patch("hunt.vision_gpu.USE_DIRECTML", True)
class GpuTests(unittest.TestCase):
    @patch("hunt.vision_gpu.ort")
    def test_linux_provider_selection(self, ort):
        session = ort.InferenceSession.return_value
        session.run.return_value = [np.zeros((1, 2, 2))]
        for provider in ("CPUExecutionProvider", "CUDAExecutionProvider"):
            ort.get_available_providers.return_value = [provider]
            session.get_providers.return_value = [provider]
            with patch("hunt.vision_gpu.USE_DIRECTML", False), patch("hunt.vision_gpu.BACKEND", "auto"):
                VisionModel(Path("fake.onnx"), (32, 32))
            self.assertEqual(ort.InferenceSession.call_args.kwargs["providers"][0][0], provider)
        ort.preload_dlls.assert_called_once_with(directory="")

    @patch("hunt.vision_gpu.ort")
    def test_tensorrt_uses_local_cache_and_requires_requested_provider(self, ort):
        session = ort.InferenceSession.return_value
        session.run.return_value = [np.zeros((1, 2, 2))]
        session.get_providers.return_value = ["TensorrtExecutionProvider", "CUDAExecutionProvider"]
        with TemporaryDirectory() as folder, patch("hunt.vision_gpu.USE_DIRECTML", False), patch(
            "hunt.vision_gpu.BACKEND", "tensorrt"
        ), patch("hunt.vision_gpu._nvidia_paths"):
            path = Path(folder) / "fake.onnx"
            VisionModel(path, (32, 32))
            providers = ort.InferenceSession.call_args.kwargs["providers"]
            self.assertEqual([name for name, _ in providers], session.get_providers.return_value)
            self.assertEqual(Path(providers[0][1]["trt_engine_cache_path"]), path.resolve().parent / ".trt-cache")
            self.assertTrue(providers[0][1]["trt_fp16_enable"])
            session.get_providers.return_value = ["CUDAExecutionProvider"]
            with self.assertRaises(RuntimeError):
                VisionModel(path, (32, 32))

    @patch("hunt.vision_gpu.ort")
    def test_selects_discrete_adapter_and_requires_gpu_execution(self, ort):
        ort.get_available_providers.return_value = ["DmlExecutionProvider"]
        ort.get_ep_devices.return_value = [device(0, 0), device(2, 1)]
        session = ort.InferenceSession.return_value
        session.get_providers.return_value = ["DmlExecutionProvider", "CPUExecutionProvider"]
        session.get_inputs.return_value = [SimpleNamespace(name="image")]
        session.run.return_value = [np.zeros((1, 2, 2))]
        model = VisionModel(Path("fake.onnx"), (392, 224), dynamic=True)
        self.assertEqual(model.device, "GPU 2")
        options = ort.SessionOptions.return_value
        self.assertFalse(options.enable_mem_pattern)
        options.add_session_config_entry.assert_called_once_with("session.disable_cpu_ep_fallback", "1")
        options.add_free_dimension_override_by_name.assert_any_call("width", 392)
        options.add_free_dimension_override_by_name.assert_any_call("height", 224)
        session.disable_fallback.assert_called_once()
        self.assertEqual(session.run.call_args.args[1]["image"].shape, (1, 3, 224, 392))
        session.run.return_value = [np.array([[np.nan]])]
        with self.assertRaises(ValueError):
            model.infer(np.zeros(1))

    @patch("hunt.vision_gpu.ort")
    def test_no_silent_fallback(self, ort):
        ort.get_ep_devices.return_value = []
        with self.assertRaises(RuntimeError):
            adapter()
        ort.get_available_providers.return_value = ["DmlExecutionProvider"]
        ort.get_ep_devices.return_value = [device(0, 1)]
        session = ort.InferenceSession.return_value
        session.get_providers.return_value = ["CPUExecutionProvider"]
        with self.assertRaises(RuntimeError):
            VisionModel(Path("fake.onnx"), (640, 640))
        session.run.assert_not_called()

    @patch("hunt.vision_gpu.ort")
    def test_models_take_turns_on_the_gpu(self, ort):
        # Two DirectML sessions running at once crashed the controller when a hunt started.
        ort.get_available_providers.return_value = ["DmlExecutionProvider"]
        ort.get_ep_devices.return_value = [device(0, 1)]
        session = ort.InferenceSession.return_value
        session.get_providers.return_value = ["DmlExecutionProvider"]
        session.get_inputs.return_value = [SimpleNamespace(name="image")]
        session.run.return_value = [np.zeros((1, 2, 2))]
        people = VisionModel(Path("people.onnx"), (640, 640))
        depth = VisionModel(Path("depth.onnx"), (392, 224), dynamic=True)
        running, most = 0, 0
        inside, release = threading.Event(), threading.Event()

        def run(*_):
            nonlocal running, most
            running += 1
            most = max(most, running)
            inside.set()
            release.wait(5)
            running -= 1
            return [np.zeros((1, 2, 2))]

        session.run.side_effect = run
        first = threading.Thread(target=people.infer, args=(np.zeros(1),))
        second = threading.Thread(target=depth.infer, args=(np.zeros(1),))
        try:
            first.start()
            inside.wait(5)
            second.start()
            second.join(0.2)  # time enough to get onto the GPU if nothing stops it
        finally:
            release.set()
            first.join(5)
            second.join(5)
        self.assertEqual(most, 1)
        self.assertEqual(session.run.call_count, 4)  # two checks at startup, then one each

    @patch("hunt.eyes.Change")
    @patch("hunt.eyes.distances", side_effect=RuntimeError("device removed"))
    @patch("hunt.follow.find_people", side_effect=RuntimeError("device removed"))
    @patch("hunt.eyes.VisionModel")
    @patch("hunt.follow.VisionModel")
    def test_inference_failure_is_logged_with_its_reason(self, *_):
        camera = Mock(frame=Mock(), frame_time=1.0)
        camera.frames.return_value = [(camera.frame, camera.frame_time)]
        finder, eyes = Finder(camera, Mock()), Eyes(camera, Mock())
        for looks, model, start in (
            (finder, "people", lambda: finder.start(Mock(chasing=False))),
            (eyes, "depth", eyes.start),
        ):
            start()
            until = time.monotonic() + 5
            while not looks.failed and time.monotonic() < until:
                time.sleep(0.01)
            looks.stop()
            self.assertIs(looks.failed, True)
            looks._log.add.assert_called_once_with(
                "GPU inference failed", model=model, why="RuntimeError('device removed')"
            )

    def test_worker_failure_overrides_forward_motion(self):
        for people_failed in (True, False):
            follower = Follower(Mock(failed=people_failed), Mock(), Mock(depth_failed=not people_failed))
            follower.start(0)
            self.assertIsNone(follower.steer(1, 55, FORWARD))
            self.assertIn("GPU", follower.gave_up)
