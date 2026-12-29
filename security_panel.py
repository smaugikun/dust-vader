"""Local-only Xiaomi account and vacuum connection controls."""

import io
import json
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from ipaddress import IPv4Address
from pathlib import Path
from tkinter import messagebox, ttk

import av

from controller import settings
from controller.robot import SUPPORTED_MODEL, Robot
from setup.get_token import CONFIG, SERVERS, Cloud, save_config
from setup.setup_models import ModelInstallError, install_hunt


class SetupError(Exception):
    """Only show messages written locally, never Xiaomi response data."""


def prepare(cloud, previous, devices=None):
    server = previous.get("server")
    if server not in SERVERS or not previous.get("did") or previous.get("model") != SUPPORTED_MODEL:
        raise SetupError("Invalid setup. Back up and move config.json to pair again.")
    if (str(previous.get("user_id", cloud.user_id)) != str(cloud.user_id)
            or not str(cloud.user_id).isdecimal() or not str(previous["did"]).isdecimal()
            or not isinstance(cloud.pass_token, str) or not cloud.pass_token.strip()):
        raise SetupError("Sign in with the original Xiaomi account.")
    if devices is None:
        devices = cloud.vacuums(server)
    matches = [
        d
        for d in devices
        if str(d.get("did")) == str(previous["did"]) and d.get("model") == previous.get("model")
    ]
    if len(matches) != 1:
        raise SetupError("Original vacuum not found. Check pairing in Xiaomi Home and try again.")
    device = matches[0]
    token = device.get("token") or ""
    if not re.fullmatch("[0-9a-fA-F]{32}", token):
        raise SetupError("No valid token was returned. Finish pairing before retrying.")
    ip = str(IPv4Address(device["localip"]))
    if cloud.camera_connection(server, str(previous["did"])) not in ("cs2", "tutk"):
        raise SetupError("Camera access could not be confirmed. Check Xiaomi Home.")
    robot = Robot(ip, token)
    try:
        if (
            int.from_bytes(robot.device_id, "big") != (int(previous["did"]) & 0xFFFFFFFF)
            or robot.identity()[0] != previous["model"]
        ):
            raise SetupError("Device identity mismatch. Check the vacuum and network.")
    finally:
        robot.close()
    return previous | {
        "user_id": str(cloud.user_id),
        "ip": ip,
        "token": token,
        "pass_token": cloud.pass_token,
    }


def refresh(events, region="de"):
    try:
        original = CONFIG.read_bytes() if CONFIG.exists() else None
        previous = json.loads(original) if original is not None else {}
        if not isinstance(previous, dict) or region not in SERVERS:
            raise SetupError("Check the saved configuration and Xiaomi region.")
        cloud = Cloud()
        cloud.login(lambda picture: events.put(("qr", picture)))
        events.put(("status", "Signed in. Verifying this vacuum on your network..."))
        devices = None
        if original is None:
            devices = [d for d in cloud.vacuums(region) if d.get("model") == SUPPORTED_MODEL]
            if len(devices) != 1:
                raise SetupError(
                    "Expected one Vacuum 5 Pro. Check region and pairing. For multiple devices use config.example.json."
                )
            previous = dict(server=region, model=SUPPORTED_MODEL, did=str(devices[0]["did"]))
        elif not previous.get("server"):
            previous["server"] = region
        updated = prepare(cloud, previous, devices)
        events.put(("ready", (original, updated, updated["token"] != previous.get("token"))))
    except SetupError as exc:
        events.put(("error", str(exc)))
    except SystemExit:
        events.put(("error", "Login expired or declined. Request a fresh QR code and try again."))
    except Exception:
        events.put(("error", "Refresh failed. Check Xiaomi Home, Wi-Fi and the PC connection."))


def qr_image(data):
    with av.open(io.BytesIO(data)) as stream:
        frame = next(stream.decode(video=0))
        rgb = frame.to_ndarray(format="rgb24")
    header = f"P6\n{frame.width} {frame.height}\n255\n".encode()
    return tk.PhotoImage(data=header + rgb.tobytes(), format="PPM")


WIFI = """With the Xiaomi Robot Vacuum 5 Pro powered on, hold On/Off and Recharge together for 7 seconds until it says "Waiting to configure network".

Reconnect it in Xiaomi Home on a 2.4 GHz Wi-Fi network. When it is online, close phone video and choose Refresh token and camera here.

This disconnects Wi-Fi. Avoid a factory reset. Refresh alone only retrieves the current token."""


class Panel:
    def __init__(self, root, reason=""):
        self.root = root
        root.title("Dust Vader  |  Security")
        root.resizable(False, False)
        body = ttk.Frame(root, padding=22)
        body.pack()
        ttk.Label(body, text="Security and connection", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(
            body,
            text="Keep the controller closed during setup.",
            padding=(0, 6, 0, 15),
        ).pack(anchor="w")
        try:
            saved = json.loads(CONFIG.read_bytes())
            server = saved.get("server") if isinstance(saved, dict) else None
        except (OSError, ValueError):
            server = None
        self.region = tk.StringVar(value=server if server in SERVERS else "de")
        ttk.Label(body, text="Xiaomi Home server region").pack(anchor="w")
        self.regions = ttk.Combobox(body, values=SERVERS, textvariable=self.region, state="readonly")
        self.regions.pack(fill="x", pady=5)
        if server in SERVERS:
            self.regions.configure(state="disabled")
        self.events = queue.Queue()
        self.buttons = []
        self.recorded = settings.load().get("voice_output") == "stream"
        for label, action in [
            (
                "Refresh token and camera  |  Scan QR" if CONFIG.exists() else "Connect vacuum  |  Scan QR",
                self.start,
            ),
            ("Hunt model settings", self.model_settings),
            ("Install Hunt models", self.models),
            ("Build camera and speaker bridge", self.bridge),
            (self.speech_label(), self.speech),
            ("Reset Wi-Fi  |  Robot and phone guide", lambda: messagebox.showinfo("Wi-Fi reset", WIFI)),
            ("Review Xiaomi account devices  |  Browser", self.account),
            ("Open controller", self.drive),
        ]:
            button = ttk.Button(body, text=label, command=action, padding=8)
            button.pack(fill="x", pady=3)
            self.buttons.append(button)
            if action == self.speech:
                self.speech_button = button
        text = "Scan with Xiaomi Home. Refresh verifies the device before saving."
        if reason:
            text = (
                f"The controller couldn't connect. {reason}\n\nFix that and choose Open controller. "
                "If you paired the vacuum again, choose Refresh token and camera first."
            )
        self.status = ttk.Label(body, text=text, wraplength=410, padding=(0, 12, 0, 0))
        self.status.pack(anchor="w")
        self.picture = ttk.Label(body)
        self.picture.pack()
        # Reserve the full status line even when a short message is showing.
        root.update_idletasks()
        root.minsize(max(root.winfo_reqwidth(), 454), 1)

    def speech_label(self):
        if self.recorded:
            return "Hunt voices on  |  Use Xiaomi preview only"
        return "Hunt voices off  |  Use character voices"

    def speech(self):
        try:
            settings.save(voice_output="native" if self.recorded else "stream")
        except OSError:
            self.status.configure(text="Could not save speech settings. Check file access.")
            return
        self.recorded = not self.recorded
        self.speech_button.configure(text=self.speech_label())
        self.status.configure(text=(
            "The computer plays Hunt lines through the camera bridge. Press T while stopped to preview."
            if self.recorded else "Hunt speech is off. Press T while stopped to hear the voice installed on the vacuum."
        ))

    def bridge(self):
        from setup.setup_bridge import build

        if messagebox.askokcancel("Camera bridge", "Install Git and Go 1.26+ first. Enable video in Xiaomi Home "
                                 "and close the phone video. Download and build go2rtc? This replaces the "
                                 "installed bridge only after a successful build."):
            self._install(build, "Building the camera bridge. Keep this window open...",
                          "Bridge installed. Close phone video before opening the controller.",
                          "Build failed. Check Git, Go and docs/setup.md. Close the controller and retry.")

    def model_settings(self):
        from setup.model_settings import show

        show(self.root, self.status)

    def models(self):
        if messagebox.askokcancel("Install Hunt models", (
            "Install the local llama.cpp runtime and the person and depth models? "
            "If the default Qwen3.5 9B model is missing, this also downloads about 6.6 GB. "
            "On compatible NVIDIA PCs, setup adds about 670 MB for CUDA. "
            "To use your own model, select it in Hunt model settings first."
        )):
            self._install(lambda: install_hunt(lambda text: self.events.put(("status", text))),
                          "Checking and downloading Hunt files. Keep this window open...",
                          "Hunt files installed. Check the camera bridge, then open the controller.",
                          "Installation failed. Check free space, network access and docs/setup.md.")

    def _install(self, action, progress, success, failure):
        def run():
            try:
                result = action()
            except ModelInstallError as error:
                self.events.put(("error", str(error)))
            except (Exception, SystemExit):
                self.events.put(("error", failure))
            else:
                self.events.put(("done", result or success))

        for button in self.buttons:
            button.configure(state="disabled")
        self.status.configure(text=progress)
        threading.Thread(target=run, daemon=True).start()
        self.root.after(100, self.poll)

    def drive(self):
        subprocess.Popen([sys.executable, str(Path(__file__).with_name("drive.py"))])
        self.root.destroy()

    def account(self):
        messagebox.showinfo(
            "Xiaomi account",
            "Sign in and select Manage devices. Review unfamiliar "
            "devices before removing them. This may require signing in again.",
        )
        webbrowser.open("https://id.mi.com/")

    def start(self):
        self.regions.configure(state="disabled")
        for button in self.buttons:
            button.configure(state="disabled")
        self.status.configure(text="Requesting a Xiaomi login QR code. Close this window to cancel.")
        threading.Thread(target=refresh, args=(self.events, self.region.get()), daemon=True).start()
        self.root.after(100, self.poll)

    def poll(self):
        try:
            kind, data = self.events.get_nowait()
        except queue.Empty:
            self.root.after(100, self.poll)
            return
        self.picture.configure(image="")
        self.image = None
        if kind == "qr":
            try:
                for button in self.buttons:
                    button.pack_forget()
                self.image = qr_image(data)
                self.picture.configure(image=self.image)
                self.root.update_idletasks()
                if self.root.winfo_reqheight() > self.root.winfo_screenheight() - 70:
                    self.image = self.image.subsample(2)
                    self.picture.configure(image=self.image)
                data = "Scan privately with Xiaomi Home. Close this window to cancel."
            except Exception:
                data = "Could not display the QR. Close this window and retry."
        else:
            for button in self.buttons:
                button.pack(fill="x", pady=3, before=self.status)
        if kind in ("qr", "status"):
            self.status.configure(text=data)
            self.root.after(100, self.poll)
            return
        if kind == "ready":
            original, updated, changed = data
            try:
                if (CONFIG.read_bytes() if CONFIG.exists() else None) != original:
                    data = "Configuration changed during sign-in. Please retry."
                else:
                    save_config(updated)
                    self.buttons[0].configure(text="Refresh token and camera  |  Scan QR")
                    self.region.set(updated["server"])
                    self.regions.configure(state="disabled")
                    data = (
                        "New local token verified and saved. Camera login refreshed."
                        if changed
                        else "Camera login refreshed. The local token is unchanged."
                    )
            except OSError:
                data = "Could not update the configuration. Check file access and retry."
        if not CONFIG.exists():
            self.regions.configure(state="readonly")
        self.status.configure(text=data)
        for button in self.buttons:
            button.configure(state="normal")


if __name__ == "__main__":
    window = tk.Tk()
    Panel(window, *sys.argv[1:2])
    window.mainloop()
