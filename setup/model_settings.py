"""Local Hunt model selection shared by the desktop and inference workers."""

import os
from pathlib import Path

from controller import ROOT, settings
from setup.downloads import GGUF_FILES

MODELS = ROOT / "models"
DEFAULT_MODEL = "qwen3.5-9b"
RUNTIME = MODELS / "llama.cpp" / ("llama-server.exe" if os.name == "nt" else "llama-server")
CUDA_RUNTIME = MODELS / "llama.cpp-cuda" / RUNTIME.name
DEVICES = ("auto", "CUDA0", "Vulkan0", "Vulkan1", "Vulkan2", "Vulkan3", "cpu")
PROVIDERS = ("auto", "cpu", "directml", "cuda", "tensorrt")


def model_directory() -> Path:
    value = settings.load().get("hunt_gguf_folder")
    return MODELS / value if isinstance(value, str) and value else MODELS / DEFAULT_MODEL


def model_device() -> str:
    value = settings.load().get("llama_device")
    return value if value in DEVICES else "auto"


def vision_provider() -> str:
    value = settings.load().get("vision_provider")
    if isinstance(value, str) and value:
        return value.lower()
    return os.getenv("VACUUM_VISION_PROVIDER", "auto").lower()


def has_model(directory: Path) -> bool:
    try:
        for name in GGUF_FILES:
            with (directory / name).open("rb") as file:
                if file.read(4) != b"GGUF":
                    return False
    except OSError:
        return False
    return True


def installed(directory: Path) -> list[str]:
    if not directory.is_dir():
        return []
    return sorted(folder.name for folder in directory.iterdir() if folder.is_dir() and has_model(folder))


def save_model(folder: str, device: str, provider: str) -> None:
    if device not in DEVICES or provider not in PROVIDERS:
        raise ValueError("Select an available device and vision provider.")
    path = MODELS / folder
    if path != MODELS / DEFAULT_MODEL and not has_model(path):
        raise ValueError("Choose a folder with both model.gguf and mmproj.gguf.")
    settings.save(hunt_gguf_folder=path.name if path.parent == MODELS else str(path),
                  llama_device=device, vision_provider=provider)


def show(parent, status):
    import tkinter as tk
    from tkinter import filedialog, ttk

    window = tk.Toplevel(parent)
    window.title("Dust Vader  |  Hunt models")
    window.transient(parent)
    window.resizable(False, False)
    body = ttk.Frame(window, padding=20)
    body.pack()
    body.columnconfigure(0, weight=1)
    ttk.Label(body, text="Hunt model settings", font=("Segoe UI", 15, "bold")).grid(
        row=0, columnspan=2, sticky="w")
    ttk.Label(body, text="Vision-language model folder", padding=(0, 14, 0, 4)).grid(row=1, sticky="w")
    current = model_directory()
    try:
        choices = installed(MODELS)
    except OSError:
        choices = []
    folder = ttk.Combobox(body, width=48, values=choices)
    folder.set(current.name if current.parent == MODELS else str(current))
    folder.grid(row=2, sticky="ew")
    ttk.Label(body, wraplength=430, text=(
        "Select an installed model or browse to a folder containing model.gguf and its matching "
        "mmproj.gguf. Use Install Hunt models to download the default Qwen3.5 9B."
    )).grid(row=3, columnspan=2, sticky="w", pady=8)
    ttk.Label(body, text="Vision device  |  Auto tries NVIDIA CUDA, then Vulkan").grid(
        row=4, columnspan=2, sticky="w")
    device = ttk.Combobox(body, values=DEVICES, state="readonly")
    device.set(model_device())
    device.grid(row=5, columnspan=2, sticky="ew", pady=(5, 12))
    ttk.Label(body, text="ONNX provider for person detection and depth").grid(row=6, columnspan=2, sticky="w")
    provider = ttk.Combobox(body, values=PROVIDERS, state="readonly")
    provider.grid(row=7, columnspan=2, sticky="ew", pady=5)
    provider.set(vision_provider())
    note = ttk.Label(body, wraplength=430, text="Changes apply when the controller opens.")
    note.grid(row=8, columnspan=2, sticky="w", pady=6)

    def browse():
        selection = filedialog.askdirectory(parent=window)
        if selection:
            folder.set(selection)

    def defaults():
        folder.set(DEFAULT_MODEL)
        device.set("auto")
        provider.set("auto")
        note.configure(text="Save to return to Qwen3.5 9B and automatic device selection.")

    def save():
        try:
            save_model(folder.get().strip(), device.get(), provider.get())
        except (OSError, ValueError) as error:
            note.configure(text=str(error) if isinstance(error, ValueError) else "Cannot save settings.json.")
            return
        status.configure(text="Hunt settings saved. Open the controller to use them.")
        window.destroy()

    ttk.Button(body, text="Browse", command=browse).grid(row=2, column=1, padx=(6, 0))
    ttk.Button(body, text="Defaults", command=defaults).grid(row=9, column=0, sticky="w")
    ttk.Button(body, text="Save", command=save).grid(row=9, column=1, sticky="e")
    window.grab_set()
