"""Read the pinned build and model sources only when an installer runs."""

import json
import re
from urllib.parse import urlsplit

from controller import ROOT

DETECTOR = "yolox_s.onnx"
DEPTH = "depth_anything_v2_indoor.onnx"
GGUF_FILES = ("model.gguf", "mmproj.gguf")
RUNTIMES = ("win32", "linux", "win32-cuda", "win32-cudart", "linux-cuda", "linux-cudart")


def sources():
    data = json.loads((ROOT / "downloads.json").read_bytes())
    try:
        bridge = data["bridge"]
        if not re.fullmatch(r"[a-f0-9]{40}", bridge["revision"]):
            raise ValueError("Invalid bridge revision.")
        urls = [bridge["repository"]]
        for group, names in (("models", (DETECTOR, DEPTH)), ("qwen", GGUF_FILES), ("runtime", RUNTIMES)):
            for name in names:
                item = data[group][name]
                if not re.fullmatch(r"[a-f0-9]{64}", item["sha256"]):
                    raise ValueError(f"Invalid digest for {name}.")
                urls.append(item["url"])
        for url in urls:
            parsed = urlsplit(url)
            if not url.startswith("https://") or not parsed.hostname or parsed.username is not None:
                raise ValueError("Use an HTTPS download address without credentials.")
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Check the fields in downloads.json.") from error
    return data
