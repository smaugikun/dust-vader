# Dust Vader

Drive a **Xiaomi Robot Vacuum 5 Pro** with a keyboard, gamepad or a browser on your desktop or phone. Watch live video or play hide-and-seek in **Hunt**, an experimental mode where the vacuum searches for you and can speak in your chosen voice.

Dust Vader runs on your computer. Keep the desktop controller open while using the browser. The only supported vacuum is the **5 Pro** (`xiaomi.vacuum.ov21gl`).

![Dust Vader desktop controller showing a simulated Hunt session](docs/patrol.gif)

## Quick start

For Windows x64, install [Python 3.12](https://www.python.org/downloads/windows/) with the Python launcher, pip and Tcl/Tk. Linux users can follow the [Ubuntu instructions](docs/setup.md#linux-desktop).

1. Pair the vacuum in Xiaomi Home. Connect your computer and vacuum to the same trusted local network. Have your phone ready to approve sign-in.
2. On GitHub, choose **Code → Download ZIP**. Extract the ZIP to a private folder where you can save files.
3. Open PowerShell in the folder containing `drive.py` and run

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe security_panel.py
   ```

4. In [Security and connection](docs/setup.md#pairing), select your Xiaomi Home region and choose **Connect vacuum**. Scan the QR code in Xiaomi Home and approve sign-in. This step checks camera access even if you only plan to drive. For multiple vacuums or local credentials, see [manual setup](docs/setup.md#multiple-vacuums-or-manual-setup).
5. Choose **Open controller**. The app requests **100% speaker volume** each time it opens. Press **Page Down** while stopped to lower it.

Next time, run `.\.venv\Scripts\python.exe drive.py` from the same folder. To change setup before the controller starts, run `.\.venv\Scripts\python.exe security_panel.py`.

**Optional downloads** start when you confirm **Build camera and speaker bridge** or **Install Hunt models** in the setup panel. With the camera and Hunt files installed, opening the controller loads the AI model onto your computer even before you press **H**.

## Driving

**Space** or **Stop** requests a stop, including during Hunt or a return to the dock. Check that the vacuum has stopped. If the controller shows **NO ANSWER**, use the physical button on the vacuum immediately.

| Desktop control | Action |
| --- | --- |
| W or ↑ | Hold to drive forward. Release to stop. |
| A or ← | Hold to turn left. |
| D or → | Hold to turn right. |
| S or ↓ | Turn around. The vacuum does not reverse. |
| H | Start or stop Hunt. |
| R | Return to the charging station. |
| T | Preview the voice while stopped. |
| Page Up / Page Down | Raise or lower the volume while stopped. |
| V, L, B, N | [Change voice, language, talk frequency or Hunt speech](docs/setup.md#optional-speech). |
| F2 | Close the controller and open connection settings. |
| Esc | Exit the controller. |

**Desktop and phone browsers** — Open the address displayed in the desktop controller. Enter its eight-character pairing code. You can drive, watch video, start Hunt, return to the station and change voice and volume settings. Use a trusted network and keep the code private.

[Browser controls](docs/setup.md#driving-and-stopping) · [Phone screenshot](docs/phone.png) · [Desktop browser screenshot](docs/browser.png)

## Optional features

Manual driving works without Go or AI models. Add only the features you want.

- [Camera and speaker](docs/setup.md#camera-and-speaker) — Build the video and audio bridge once with Git and Go.
- [Hunt voices](docs/setup.md#optional-speech) — Choose from six English and Slovenian voices, from a weary robot to a deadpan lab assistant. Your computer plays the clips through the vacuum without changing its installed voice. [Add your own voices or languages](docs/setup.md#adding-a-voice-or-language) with a folder of WAV clips.
- [Hunt](docs/setup.md#hunt) — The vacuum uses a camera, person detection, depth estimates and a local vision model to search for people. Choose **Install Hunt models** to set up Qwen3.5 9B, YOLOX-S and Depth Anything V2 Small. Dust Vader runs Qwen locally with llama.cpp. [Select another model](docs/setup.md#model-settings) from the desktop setup panel.

Forward and Hunt can both take the vacuum off the dock. Stay nearby, block access to stairs and keep the path clear. Camera and depth estimates can be wrong.

[Setup guide](docs/setup.md) · [Troubleshooting](docs/setup.md#troubleshooting) · [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.md)
