"""Build the pinned camera bridge with the local speaker changes."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from controller import ROOT
from setup.downloads import sources

BRIDGE = ROOT / "go2rtc"


def build():
    if not shutil.which("git") or not shutil.which("go"):
        raise SystemExit("Install Git and Go 1.26 or newer, then reopen the terminal.")
    with tempfile.TemporaryDirectory(dir=BRIDGE) as folder:
        source = Path(folder)
        env = dict(os.environ, CGO_ENABLED="0" if os.name == "nt" else "1")

        def run(*command):
            subprocess.run(command, cwd=source, env=env, check=True,
                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)

        bridge = sources()["bridge"]
        run("git", "init", "-q")
        run("git", "fetch", "--depth=1", bridge["repository"], bridge["revision"])
        run("git", "checkout", "-q", "--detach", bridge["revision"])
        run("git", "apply", str(BRIDGE / "speaker.patch"))
        shutil.copyfile(BRIDGE / "opus_linux.go", source / "pkg/xiaomi/miss/opus_linux.go")
        binary = "go2rtc.exe" if os.name == "nt" else "go2rtc"
        run("go", "build", "-o", binary, ".")
        (source / binary).replace(BRIDGE / binary)


if __name__ == "__main__":
    try:
        build()
    except (OSError, ValueError, subprocess.CalledProcessError):
        raise SystemExit(
            "Build failed. Close the controller and check Git, Go and codec prerequisites."
        ) from None
    print("Camera bridge installed.")
