"""Serialized camera inference with DirectML, CUDA, TensorRT or CPU."""

import os
import sys
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

# The DirectML runtime is installed in its own folder of the venv.
BACKEND = os.getenv("VACUUM_VISION_PROVIDER", "auto").lower()
runtime = Path(sys.prefix) / "gpu"
if runtime.is_dir() and BACKEND in ("auto", "directml"):
    sys.path.insert(0, str(runtime))
try:
    import onnxruntime as ort
except (ImportError, OSError):
    # A missing native runtime should only disable Hunt, never manual control.
    ort = None

# Two sessions running at once crashed this DirectML build (access violation) as soon
# as a hunt started, so the models take turns. That also covers a camera worker from
# the previous mode that is still finishing.
_ONE_AT_A_TIME = threading.Lock()


USE_DIRECTML = BACKEND == "directml" or (
    BACKEND == "auto" and sys.platform == "win32" and ort is not None
    and "CUDAExecutionProvider" not in ort.get_available_providers()
)


@lru_cache(maxsize=1)
def _nvidia_paths():
    # cuDNN loads additional engines on demand, after ORT's preload step.
    if sys.platform != "win32":
        return
    libs = Path(sys.prefix) / "Lib" / "site-packages"
    dirs = list((libs / "nvidia").glob("*/bin"))
    if BACKEND == "tensorrt":
        dirs.append(libs / "tensorrt_libs")
    os.environ["PATH"] = os.pathsep.join([*(str(d) for d in dirs if d.is_dir()), os.environ["PATH"]])


def adapter() -> tuple[int, str]:
    if ort is None or "DmlExecutionProvider" not in ort.get_available_providers():
        raise RuntimeError("DirectML provider unavailable")
    devices = [ep.device.metadata for ep in ort.get_ep_devices() if ep.ep_name == "DmlExecutionProvider"]
    if not devices:
        raise RuntimeError("DirectML graphics adapter unavailable")
    gpu = min(devices, key=lambda d: (d.get("Discrete") != "1", int(d["DxgiHighPerformanceIndex"])))
    return int(gpu["DxgiAdapterNumber"]), gpu["Description"]


class VisionModel:
    def __init__(self, path: Path, size: tuple[int, int], *, dynamic: bool = False):
        if ort is None:
            raise RuntimeError("Cannot load ONNX Runtime. Check requirements.txt and native libraries.")
        if BACKEND not in ("auto", "directml", "cuda", "tensorrt", "cpu"):
            raise ValueError("Invalid VACUUM_VISION_PROVIDER")
        index, self.device = adapter() if USE_DIRECTML else (0, "CPU")
        options = ort.SessionOptions()
        options.enable_mem_pattern = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        if USE_DIRECTML:
            options.add_session_config_entry("session.disable_cpu_ep_fallback", "1")
        width, height = size
        if dynamic:
            options.add_free_dimension_override_by_name("height", height)
            options.add_free_dimension_override_by_name("width", width)
        providers = []
        if USE_DIRECTML:
            providers.append(("DmlExecutionProvider", {"device_id": index}))
        elif BACKEND in ("cuda", "tensorrt") or (
            BACKEND == "auto" and "CUDAExecutionProvider" in ort.get_available_providers()
        ):
            _nvidia_paths()
            ort.preload_dlls(directory="")
            self.device = "CUDA 0"
            if BACKEND == "tensorrt":
                cache = path.resolve().parent / ".trt-cache"
                cache.mkdir(exist_ok=True)
                providers.append(("TensorrtExecutionProvider", {
                    "trt_engine_cache_enable": True,
                    "trt_engine_cache_path": str(cache),
                    "trt_max_workspace_size": 1024**3,
                    "trt_fp16_enable": True,
                    "trt_builder_optimization_level": 1,
                }))
                self.device = "TensorRT FP16"
            providers.append(("CUDAExecutionProvider", {"device_id": index, "cudnn_conv_algo_search": "HEURISTIC"}))
        else:
            providers.append(("CPUExecutionProvider", {}))
        self._session = ort.InferenceSession(str(path), options, providers=providers)
        self._session.disable_fallback()
        if self._session.get_providers()[0] != providers[0][0]:
            raise RuntimeError("Vision provider unavailable")
        self._input = self._session.get_inputs()[0].name
        # Compile and verify before allowing a departure from the dock.
        self.infer(np.zeros((1, 3, height, width), dtype=np.float32))

    def infer(self, picture: np.ndarray) -> np.ndarray:
        with _ONE_AT_A_TIME:
            output = self._session.run(None, {self._input: picture})[0][0]
        if not np.isfinite(output).all():
            raise ValueError("Invalid GPU output")
        return output
