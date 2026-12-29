"""Build the pinned camera bridge with the local speaker changes."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

REVISION = "085d6ab6dbccc86b41f6416ff6dd072ed557ca72"
ROOT = Path(__file__).resolve().parent / "go2rtc"


def build():
    if not shutil.which("git") or not shutil.which("go"):
        raise SystemExit("Install Git and Go 1.26 or newer, then reopen the terminal.")
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        source = Path(folder)
        env = dict(os.environ, CGO_ENABLED="0" if os.name == "nt" else "1")

        def run(*command):
            subprocess.run(command, cwd=source, env=env, check=True,
                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)

        run("git", "init", "-q")
        run("git", "fetch", "--depth=1", "https://github.com/AlexxIT/go2rtc.git", REVISION)
        run("git", "checkout", "-q", "--detach", REVISION)
        run("git", "apply", str(ROOT / "speaker.patch"))
        shutil.copyfile(ROOT / "opus_linux.go", source / "pkg/xiaomi/miss/opus_linux.go")
        binary = "go2rtc.exe" if os.name == "nt" else "go2rtc"
        run("go", "build", "-o", binary, ".")
        (source / binary).replace(ROOT / binary)


if __name__ == "__main__":
    try:
        build()
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit(
            "Build failed. Close the controller and check Git, Go and codec prerequisites."
        ) from None
    print("Camera bridge installed.")
