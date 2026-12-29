# Setup and troubleshooting

[Dust Vader](../README.md) | [Pairing](#pairing) | [Camera](#camera-and-speaker) | [Hunt](#hunt) | [Voices](#optional-speech) | [Troubleshooting](#troubleshooting)

Start with [manual driving](../README.md#quick-start). Once connected, add the camera bridge for video and speech. Install the vision models and Ollama only if you want Hunt.

## What to install

| Feature | Requirements |
| --- | --- |
| Manual driving | Paired vacuum, same accessible LAN, desktop display, 64-bit Python 3.12 with Tk, packages in requirements.txt |
| Phone | Modern browser on the same trusted LAN, access to the desktop |
| Camera and recorded speech | Internet for Xiaomi sign-in and camera authorization, Xiaomi Home video enabled, patched go2rtc, Git, Go 1.26+ for building |
| Hunt | Camera, both ONNX files, Ollama with a local vision model and enough memory for concurrent inference |

For Hunt, start with 16 GB system memory, 10 GB free disk and a recent GPU with roughly 10 GB or more available VRAM. These are planning estimates. The standard Windows installation uses DirectML. Ollama manages its own acceleration.

## Install from Git

Already extracted the ZIP and installed dependencies? Activate the environment in the project folder with `.\.venv\Scripts\Activate.ps1` and skip to [pairing](#pairing). For a private Git clone, sign in with an account that has read access.

### Windows

Install [Git for Windows](https://git-scm.com/download/win) and [Python 3.12](https://www.python.org/downloads/windows/) with the Python launcher, pip and Tcl/Tk. Install the [Microsoft Visual C++ x64 runtime](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist) if a native library fails to load.

```powershell
git clone https://github.com/smaugikun/dust-vader.git
cd dust-vader
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, use `.\.venv\Scripts\python.exe` in place of `python` for every subsequent command.

### Linux desktop (Ubuntu 24.04 example, untested)

```bash
sudo apt update
sudo apt install git python3.12 python3.12-venv python3-tk libgl1 libx11-6 libwayland-client0 libasound2t64
git clone https://github.com/smaugikun/dust-vader.git
cd dust-vader
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### Desktop libraries

PySDL3 may download SDL binaries on first import. Allow access to GitHub. If unavailable, install [SDL3](https://github.com/libsdl-org/SDL/releases) for your platform and set `SDL_BINARY_PATH` to the library directory. PyAV wheels provide the video and audio codecs. No separate FFmpeg command is needed.

## Pairing

1. Pair the robot in Xiaomi Home, connect it to Wi-Fi and finish mapping. Name the rooms and choose the correct active floor. Enable video in Xiaomi Home if you plan to use the camera. Close phone video before starting desktop video.
2. Run `python security_panel.py`. Select the Xiaomi cloud server for your account region. Common choices are `de` for Europe, `us` for the US and `cn` for mainland China. Other available codes are `ru`, `tw`, `sg`, `in` and `i2`.
3. Choose **Connect vacuum**, scan the displayed QR with Xiaomi Home and approve sign-in on your phone. The app looks for exactly one supported device, retrieves its local token and verifies camera access and local identity before saving. Close the panel to cancel.
4. Choose **Open controller** for manual use, or close the panel and continue with optional setup. **F2** closes the controller and reopens connection tools. Refresh checks the saved device and account. A failed refresh leaves the previous file intact.

**Manual alternative.** Copy [config.example.json](../config.example.json) to `config.json` and replace the placeholders locally with your robot's LAN IPv4 address, 32-digit hexadecimal local token, decimal Xiaomi device ID and server code. Keep the model field unchanged. For multiple devices, supply the intended device ID and region in this file and use **Refresh token and camera** to retrieve the remaining details. For manual-only operation, supply valid local credentials and skip cloud refresh. A local token alone cannot authorize camera or cloud map access. Use a private file mode such as `chmod 600 config.json` on Linux.

## Camera and speaker

Install [Git](https://git-scm.com/downloads) and [Go](https://go.dev/doc/install) 1.26 or newer. Reopen the terminal, reactivate the environment and check `go version`. On Linux also run `sudo apt install build-essential pkg-config libopus-dev`. With the controller closed, run on either system

```sh
python setup_bridge.py
```

You can also choose **Build camera and speaker bridge** in the connection panel after installing the prerequisites. Both methods fetch [go2rtc at 085d6ab](https://github.com/AlexxIT/go2rtc/tree/085d6ab6dbccc86b41f6416ff6dd072ed557ca72), apply [the speaker patch](../go2rtc/speaker.patch), copy the Linux Opus binding and build `go2rtc/go2rtc.exe` or `go2rtc/go2rtc`. The installer replaces the executable only after success. Stock binaries lack these speaker changes. Windows loads libopus from the PyAV wheel. Linux links system libopus with cgo. The bridge listens on loopback. Account credentials are passed to its process at runtime.

## Driving and stopping

On a gamepad, push the left stick up to drive, pull down once to turn around and use the right stick to turn. A smaller sideways push gives shorter bursts. The D-pad also works. The phone has two touch sticks and accepts WASD, arrows and Space. Use **Show camera** to see video and Hunt overlays.

Release manual controls to stop driving. After a phone connection gap, center both sticks before trying again. Closing a tab or leaving the desktop window does not end Hunt or a return to the dock. Use **Stop** and check for confirmation. If the warning persists, use the physical button and retry Stop before sending other commands. Network delays can slow the response.

When leaving the dock manually, hold forward until clear. The controller requests the lowest suction and disables carpet boost when available. It tries to restore the saved settings on Home and normal exit after a confirmed stop. Keep `settings.json` until restoration succeeds.

## Hunt

Hunt requires the [camera bridge](#camera-and-speaker) and more than 20% battery. **M** switches between Patrol and Pounce before launch. **G** starts Hunt and can take the robot off the dock. Departure uses status and charging contacts before vision-guided search starts. Keep the space in front of the dock clear.

Choose **Install or verify vision models** in the connection panel or run `python setup_models.py`. It checks SHA-256 before installing either file beside `drive.py`. Move an unexpected file aside before retrying. For manual download use the exact files below, then rerun the verifier.

| Local file | Source and purpose |
| --- | --- |
| `yolox_s.onnx` | [YOLOX-S official export](https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx) detects people using 640 × 640 input |
| `depth_anything_v2_indoor.onnx` | [ONNX conversion](https://huggingface.co/Rishabh12j/depth-anything-v2-metric-indoor-small-ONNX/resolve/main/onnx/model.onnx) of [Depth Anything V2 Metric Indoor Small](https://huggingface.co/depth-anything/Depth-Anything-V2-Metric-Indoor-Small-hf) estimates obstacles at 392 × 224 |

Install [Ollama](https://ollama.com/download) and start it. The default vision model is [Qwen3.5 9B](https://ollama.com/library/qwen3.5:9b). To ensure the model belongs to the desktop user on Linux, run a separate server in one terminal with `OLLAMA_HOST=127.0.0.1:11435 ollama serve` and set `export OLLAMA_HOST=127.0.0.1:11435` in the terminal running the following commands. Windows can use the normal Ollama tray service.

```sh
ollama pull qwen3.5:9b
ollama list
```

Stop the temporary server after downloading. The controller starts its own local server on a free loopback port with cloud use disabled. It looks in `OLLAMA_MODELS`, then an existing project `models/`, then `~/.ollama/models`. If needed, set `OLLAMA_MODELS` to the same absolute directory used by the download server. See [Ollama storage settings](https://docs.ollama.com/faq). To try another installed local vision tag set `$env:VACUUM_QWEN_MODEL="qwen3-vl:8b-instruct"` in PowerShell or `export VACUUM_QWEN_MODEL=qwen3-vl:8b-instruct` in Bash, substituting the desired tag. Other models are unverified and must accept images and structured JSON output.

### Patrol vision and routing

Clear `VACUUM_QWEN_MODEL` and restart to restore Qwen3.5. Both models can mistake a closed door for a passage. Hunt uses YOLOX to find people, depth estimates to check clearance and Qwen to identify rooms and possible exits.

The default setting for `VACUUM_VISION_PROVIDER` is `auto`. Set it to `cpu` if GPU initialization fails. The other options are `directml`, `cuda` and `tensorrt`. Each requires a compatible ONNX Runtime installation. NVIDIA support is experimental.

When a verified pose and floor are available, patrol prefers the closest unsearched room by doorway count. For equally short routes it favors visible doorways and branches reaching more unsearched rooms. This only ranks existing camera and depth candidates. It cannot verify that a door is open.

### Sighting and recovery

YOLOX proposes a person and Qwen checks the picture. Weak close detections need agreement across two views. A persistent weak track times out after about six seconds without significant changes. A stronger stationary track can hold attention for up to 18 seconds. After repeated rejections, the robot skips that direction for up to 45 seconds near the same viewpoint. A person standing there may be missed temporarily.

After losing a confirmed person, Patrol checks the last sighting and looks up to 35 degrees along the estimated direction of travel. If the person is still missing, the next full scan prioritizes visible exits near that direction. A prediction alone cannot start a forward approach. When recent scans keep returning to one or two rooms, it tries another opening or a new viewpoint. These are estimates. The robot cannot identify a specific person.

When Hunt is configured, startup reads room information from the robot and attempts to fetch its current floor from Xiaomi. It checks room IDs, names, coordinates and active map before enabling the floor for a new hunt. If unavailable, visual search may continue without map boundaries. Restart after changing floors. Private map and exploration data are in `logs/`.

### Optional speech

The default test uses the installed robot voice. In the connection panel choose **Use recordings**, open the controller with the camera connected and press **T** while stationary. **V** selects a character, **L** changes language, **N** toggles Hunt speech and **B** cycles Normal, Chatty and Quiet. Talk frequency only changes the minimum time between lines. Character selection also affects gestures. The volume keys request ten-point changes and read back the device level. Stop Hunt or manual motion before adjusting volume.

For replacement audio, use 16-bit mono PCM WAV, preferably 16 kHz. Add files such as `hunt_voice/hal/hal-en-start-1.wav`. HAL 9001 prefers `hal-en-start-1-v2.wav` and falls back to HAL 9000. The six profiles are Marvin, HAL 9000, HAL 9001, GLaDOS, Demon and Prahec. Use only material you have rights to use.

List expected files and lines for a pack with the following command. Replace `hal` with `marvin`, `glados`, `demon` or `prahec` and choose EN or SL. Complete every event for a language to make the pack selectable.

```sh
python -c "from hunt_lines import every_line; [print(x.file.name, x.text) for x in every_line('hal','EN')]"
```

With the controller closed, merge these options into `settings.json`. Preserve existing keys, including saved suction settings.

```json
{
  "voice_output": "stream",
  "hunt_character": "hal",
  "hunt_language": "EN",
  "hunt_prompts": true,
  "hunt_talk": "Normal"
}
```

Choose **Use native test only** or set `voice_output` to `native` to return to the native preview. Missing recordings cannot be played. Speaker streaming requires a live camera session.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| No reply or credentials rejected | Verify the same LAN, UDP 54321, Xiaomi region and device pairing. Disable client isolation on your trusted LAN if appropriate. Use F2 to refresh. Back up and move an invalid config out of the directory before fresh setup |
| No picture | Close other camera sessions, confirm phone video works, check the patched executable and refresh camera access |
| Phone page unavailable | Use the current desktop address. Check private network firewall rules and close duplicate instances |
| Phone address shared accidentally | Close the controller and move `page_key.txt` to private storage. Reopen to generate a new address. Reload the page after updating the controller |
| Settings cannot be saved | Back up `settings.json` and correct malformed JSON with the controller closed. Keep any pending fan restoration values |
| Hunt missing or slow | Verify model checksums, GPU drivers, free memory, Ollama path and model storage. Wait for model warm-up. Check local drive and AI logs |
| No room guidance | Verify named rooms and floor in Xiaomi Home. Relaunch and wait for the floor refresh before starting Hunt |
| No speech | Test while stationary with a current stream. Check the WAV format, full language pack and Opus library |
| Crash or freeze | Stop the robot physically first. Close orphaned bridge and model processes before reopening, especially on Linux |

Cloud endpoints, firmware behavior and video access can change. See [third-party notices](../THIRD_PARTY_NOTICES.md) and the [MIT license](../LICENSE).
