"""Install the two vision models after checking the exact published bytes."""

import hashlib
import tempfile
from pathlib import Path

import requests

MODELS = {
    "yolox_s.onnx": (
        "https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx",
        "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063",
    ),
    "depth_anything_v2_indoor.onnx": (
        "https://huggingface.co/Rishabh12j/depth-anything-v2-metric-indoor-small-ONNX/resolve/main/onnx/model.onnx",
        "c030d091f7bc81d6ae984b932f69cef5a28d1056f6b3993a5cfbd28c298a7ed5",
    ),
}


def verified(path, digest):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == digest


def install(directory):
    for name, (url, digest) in MODELS.items():
        path = directory / name
        if path.exists():
            if verified(path, digest):
                continue
            raise ValueError(f"Unexpected {name}. Move it aside before retrying.")
        with tempfile.TemporaryDirectory(dir=directory) as temp:
            target = Path(temp) / name
            with requests.get(url, stream=True, timeout=(15, 90)) as response:
                response.raise_for_status()
                with target.open("wb") as out:
                    for part in response.iter_content(1024 * 1024):
                        out.write(part)
            if not verified(target, digest):
                raise ValueError(f"{name} checksum failed. Check the source before retrying.")
            target.replace(path)


if __name__ == "__main__":
    try:
        install(Path(__file__).resolve().parent)
    except requests.RequestException:
        raise SystemExit("Download failed. Check network access or use the links in docs/setup.md.") from None
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
    print("Both vision models verified.")
