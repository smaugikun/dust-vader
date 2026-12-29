"""Install verified Hunt downloads without overwriting existing models."""

import hashlib
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

import requests

from controller import ROOT
from setup.downloads import DEPTH, DETECTOR, GGUF_FILES, sources
from setup.model_settings import (
    CUDA_RUNTIME,
    DEFAULT_MODEL,
    MODELS,
    RUNTIME,
    has_model,
    model_device,
    model_directory,
)


class ModelInstallError(ValueError):
    """A download or local file problem with a message suitable for the setup panel."""


def verified(path, digest):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest() == digest


def download(target, source, progress=None):
    with requests.get(source["url"], stream=True, timeout=(15, 90)) as response:
        response.raise_for_status()
        if not response.url.startswith("https://"):
            raise ModelInstallError("Download redirected outside HTTPS.")
        total = response.headers.get("Content-Length", "")
        size = f" of {int(total) // 1_000_000} MB" if total.isdecimal() else ""
        with target.open("xb") as out:
            for index, part in enumerate(response.iter_content(1024 * 1024)):
                out.write(part)
                if progress and index % 32 == 0:
                    progress(f"Downloading {target.name}  |  {out.tell() // 1_000_000} MB{size}")
    if progress:
        progress(f"Checking {target.name}...")
    if not verified(target, source["sha256"]):
        raise ModelInstallError(f"{target.name} checksum failed. Check downloads.json and retry.")


def install(directory, progress=None):
    models = sources()["models"]
    for name in (DETECTOR, DEPTH):
        path = directory / name
        if path.exists():
            if verified(path, models[name]["sha256"]):
                continue
            raise ModelInstallError(f"Unexpected {name}. Move it aside before retrying.")
        with tempfile.TemporaryDirectory(dir=directory) as temp:
            target = Path(temp) / name
            download(target, models[name], progress)
            target.replace(path)


def unpack_runtime(archive, directory, executable):
    """Copy the server, libraries and notices into a fresh staging directory."""
    def copy(name, stream):
        with stream, (directory / name).open("xb") as out:
            shutil.copyfileobj(stream, out)

    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as package:
            for member in package.infolist():
                name = Path(member.filename).name
                if name == executable or name.endswith(".dll") or name.startswith("LICENSE"):
                    copy(name, package.open(member))
    else:
        with tarfile.open(archive, "r:gz") as package:
            for entry in package:
                name = Path(entry.name).name
                if name == executable or ".so" in name or name.startswith("LICENSE"):
                    # Resolve library aliases within the archive, never on disk.
                    copy(name, package.extractfile(entry))
    (directory / executable).chmod(0o755)


def supports_cuda() -> bool:
    """Check the first NVIDIA GPU before fetching the optional CUDA 13 build."""
    try:
        info = subprocess.run(
            ["nvidia-smi", "--query-gpu=driver_version,compute_cap", "--format=csv,noheader,nounits"],
            capture_output=True, timeout=5, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        driver, capability = info.stdout.splitlines()[0].split(b",")
        return int(driver.split(b".")[0]) >= 580 and float(capability) >= 7.5
    except (OSError, subprocess.SubprocessError, IndexError, ValueError):
        return False


def install_packages(runtime, packages, progress):
    if runtime.is_file():
        return
    if runtime.parent.exists():
        raise ModelInstallError(f"Incomplete runtime. Move models/{runtime.parent.name} aside and try again.")
    manifest = sources()["runtime"]
    with tempfile.TemporaryDirectory(dir=MODELS) as temp:
        stage = Path(temp) / runtime.parent.name
        stage.mkdir()
        for package in packages:
            archive = Path(temp) / package
            download(archive, manifest[package], progress)
            unpack_runtime(archive, stage, runtime.name)
        stage.rename(runtime.parent)


def install_runtime(progress=None):
    if sys.platform not in ("win32", "linux") or platform.machine().lower() not in ("amd64", "x86_64"):
        raise ModelInstallError("Automatic setup requires x64 Windows or Linux.")
    install_packages(RUNTIME, (sys.platform,), progress)
    device = model_device()
    if device == "CUDA0" or (device == "auto" and supports_cuda()):
        try:
            install_packages(CUDA_RUNTIME, (sys.platform + "-cuda", sys.platform + "-cudart"), progress)
        except (OSError, ModelInstallError, tarfile.TarError, zipfile.BadZipFile):
            if device != "auto":
                raise
            return "Hunt files installed. CUDA setup failed. Using Vulkan. Retry Install Hunt models for CUDA."
        return "Hunt files installed. CUDA is available. Open the controller to test the model."


def install_hunt(progress=None):
    folder = model_directory()
    missing = not has_model(folder)
    if missing and (folder != MODELS / DEFAULT_MODEL or folder.exists()):
        raise ModelInstallError("Incomplete model folder. Check both GGUF files or choose Defaults in Hunt settings.")
    MODELS.mkdir(exist_ok=True)
    message = install_runtime(progress)
    install(ROOT, progress)
    if missing:
        with tempfile.TemporaryDirectory(dir=MODELS) as temp:
            stage = Path(temp) / DEFAULT_MODEL
            stage.mkdir()
            files = sources()["qwen"]
            for name in GGUF_FILES:
                download(stage / name, files[name], progress)
            if not has_model(stage):
                raise ModelInstallError("Expected two GGUF files. Check downloads.json.")
            stage.rename(folder)
    return message


if __name__ == "__main__":
    try:
        print(install_hunt() or "Hunt model files and runtime are installed.")
    except requests.RequestException:
        raise SystemExit("Download failed. Check network access or use the links in downloads.json.") from None
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
