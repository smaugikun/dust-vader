# Setup and troubleshooting

[Windows quick start](../README.md#quick-start) · [Linux](#linux-desktop) · [Pairing](#pairing) · [Phone and gamepad](#driving-and-stopping) · [Camera](#camera-and-speaker) · [Voices](#optional-speech) · [Hunt](#hunt) · [Troubleshooting](#troubleshooting)

Start with manual driving. Once the desktop shows the vacuum’s battery level, choose which features to add.

| I want to… | What I need |
| --- | --- |
| Drive from the desktop | Xiaomi Robot Vacuum 5 Pro, Python 3.12 with Tk, the packages in `requirements.txt` and a local connection to the vacuum |
| Drive from my phone | The desktop controller running and a browser on the same trusted network |
| Watch video or play recordings | Xiaomi Home video access and the camera bridge. Building it requires Git and Go on Windows and Linux. |
| Play hide-and-seek | A live picture, two vision models, Ollama and a local vision-language model |

## Install from Git

If you used **Download ZIP** and finished the [Windows quick start](../README.md#quick-start), skip to [driving](#driving-and-stopping). To use Git instead, install [Git](https://git-scm.com/downloads) and sign in with a GitHub account that has access to the repository.

```sh
git clone https://github.com/smaugikun/dust-vader.git
cd dust-vader
```

On Windows, continue with [step 3 of the quick start](../README.md#quick-start). Run all commands from the folder containing `drive.py`. The Windows commands use the virtual environment directly, so PowerShell activation is optional.

### Linux desktop

These instructions are for Ubuntu 24.04 and have not been tested on Linux. Start in the extracted ZIP or cloned project folder.

```bash
sudo apt update
sudo apt install python3.12 python3.12-venv python3-tk libgl1 libx11-6 libwayland-client0 libasound2t64
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python security_panel.py
```

After pairing, launch with `.venv/bin/python drive.py`. In the Windows commands below, replace `.\.venv\Scripts\python.exe` with `.venv/bin/python`.

## Pairing

1. Pair the vacuum in Xiaomi Home and confirm the computer can reach it on your local network. QR setup needs internet access and checks that Xiaomi authorizes the camera. You can install the video bridge later.
2. Open **Security and connection** with `.\.venv\Scripts\python.exe security_panel.py`. If the controller is already running, stop the vacuum and press **F2**. This closes the controller and opens the panel once the stop is confirmed.
3. Choose the server region used by your Xiaomi Home account, such as `de` for Europe, `us` for the US or `cn` for mainland China. Select **Connect vacuum** and use Xiaomi Home to scan and approve the QR code. Close the panel to cancel.
4. Wait for verification to finish. The app checks the selected vacuum on your network before saving the connection. Choose **Open controller**.

| Before pairing | After verification |
| :---: | :---: |
| [![Security and connection with the region selector and Connect vacuum button](security-pairing.png)](security-pairing.png) | [![Security and connection with the saved region locked and Refresh token and camera available](security-connected.png)](security-connected.png) |

*These Windows screenshots use a simulated connection. Select either image to enlarge it.*

**Already paired?** After reconnecting the vacuum to Wi-Fi, use **Refresh token and camera** with the original account. A failed refresh leaves the saved connection intact. If you need to reset Wi-Fi, **Reset Wi-Fi** opens instructions for the steps you perform on the vacuum and phone.

### Multiple vacuums or manual setup

Automatic pairing expects exactly one supported vacuum in the selected region. With the app closed, copy [config.example.json](../config.example.json) to `config.json` in the same folder and keep the model field unchanged.

- **Choose a specific vacuum.** Enter its decimal device ID and server region, then open the panel and choose **Refresh token and camera** to retrieve and verify its details.
- **Drive with local credentials.** Enter the vacuum’s local IPv4 address, 32-character hexadecimal token, decimal device ID and region. Launch `drive.py` directly. Camera authorization and cloud map access require Xiaomi sign-in.

Keep this file private. On Linux, restrict access with `chmod 600 config.json`.

## Driving and stopping

Use [the desktop controls](../README.md#driving) or connect a phone or gamepad. Keep a clear path in front of the dock. Holding forward can start a departure. Release forward to stop manual driving.

- **Phone.** Open the address displayed on the desktop. Push the left stick up to drive, pull it down once to turn around and move the right stick sideways to steer. Tap **Show camera** for video. **Go home** sends the vacuum to its dock.
- **Gamepad.** Use the same stick movements or the D-pad. A smaller sideways push gives shorter turns.
- **Stop.** Press **Space** or tap **Stop**. Confirm that the vacuum has stopped before issuing another command. Closing a phone tab does not cancel Hunt or a return to the dock. If the controller cannot confirm the stop, use the button on the vacuum.

During manual departure the controller requests low suction and turns off carpet boost where supported. It tries to restore the previous settings when you send the vacuum home or exit normally after a confirmed stop. Keep `settings.json` until restoration succeeds.

## Camera and speaker

1. Enable video in Xiaomi Home, confirm you can see the live picture there, then close the phone video session.
2. Install [Git](https://git-scm.com/downloads) and [Go 1.26 or newer](https://go.dev/doc/install). On Linux also run `sudo apt install build-essential pkg-config libopus-dev`. Reopen the terminal and check `git --version` and `go version`.
3. With the controller closed, reopen **Security and connection**. Choose **Build camera and speaker bridge** and leave the panel open until it reports success.
4. Choose **Open controller** and wait for a live picture on the desktop. On the phone, tap **Show camera**.

The installer downloads a [specific version of go2rtc](https://github.com/AlexxIT/go2rtc/tree/085d6ab6dbccc86b41f6416ff6dd072ed557ca72) and builds it with [speaker support](../go2rtc/speaker.patch). It replaces the existing bridge only after a successful build. Go is needed to build or rebuild the bridge. The app runs the resulting executable during use.

## Optional speech

The default **T** preview plays the vacuum’s installed Xiaomi voice. To use the included English and Slovenian recordings, choose **Use recordings** in the connection panel. Open the controller, wait for a live picture, lower the volume with **Page Down** and press **T** while stationary.

| Key | What changes |
| --- | --- |
| V | Character and Hunt gestures |
| L | Language for the selected character |
| B | Time between lines, cycling through Normal, Chatty and Quiet |
| N | Recorded speech during Hunt |
| Page Up / Page Down | Speaker volume in ten-point steps while stopped |

The speech button shows the current setting on the left and the action on the right. When it reads **Speech: recordings**, recordings are already enabled. Choose **Use native test only** to turn them off and restore the Xiaomi preview.

<details>
<summary>See the connection panel with recordings enabled</summary>

![Security and connection with recordings enabled and a reminder to press T while stopped](security-recordings.png)

</details>

### Adding recordings

Use 16-bit mono PCM WAV files, preferably at 16 kHz. Supply every line for a language to make it selectable. For example, the first English HAL line is `hunt_voice/hal/hal-en-start-1.wav`. HAL 9001 prefers a `-v2.wav` version and falls back to HAL 9000. Use only audio you have permission to use.

To list the expected files and lines in PowerShell, substitute `marvin`, `hal`, `glados`, `demon` or `prahec` and choose `EN` or `SL`.

```powershell
.\.venv\Scripts\python.exe -c "from hunt_lines import every_line; [print(x.file.name, x.text) for x in every_line('hal','EN')]"
```

## Hunt

Hunt is experimental. Stay close, block access to stairs and keep people and pets clear of the vacuum’s path. The camera can miss people, misjudge distances or mistake a closed door for an opening.

### Install the models

Plan for about 16 GB of RAM, 10 GB of free disk space and a recent GPU with roughly 10 GB of available video memory. These are estimates. Check that the [camera](#camera-and-speaker) works first.

1. In **Security and connection**, choose **Install or verify vision models**. This downloads and verifies the person detector and depth model.
2. Install [Ollama](https://ollama.com/download) and start it. On Windows, use the tray app. On Linux, run `OLLAMA_HOST=127.0.0.1:11435 ollama serve` as your desktop user in one terminal. In a second terminal, run `export OLLAMA_HOST=127.0.0.1:11435` before the next step.
3. Download [Qwen3.5 9B](https://ollama.com/library/qwen3.5:9b) and check that it appears in the list.

   ```sh
   ollama pull qwen3.5:9b
   ollama list
   ```

4. Stop the temporary Linux server after the download. Reopen Dust Vader. It starts its own local Ollama server with cloud use disabled.

If automatic installation fails, save [yolox_s.onnx](https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx) and [depth_anything_v2_indoor.onnx](https://huggingface.co/Rishabh12j/depth-anything-v2-metric-indoor-small-ONNX/resolve/main/onnx/model.onnx) beside `drive.py` under those exact names. Run **Install or verify vision models** again. If a file fails verification, move it aside and retry.

### Start and stop

Wait for a live picture and an idle or docked vacuum with **more than 20% battery**. Press **M** to choose **Patrol** or **Pounce** before starting. Press **G** or tap the mode name on your phone to start. The vacuum can leave the dock immediately. Press **Space** or tap **Stop** to end the session.

### Sighting and recovery

Patrol checks possible sightings, searches nearby rooms and looks back toward the last place it saw someone. It cannot identify a particular person. Pounce adds a short feint after a confirmed sighting.

For room guidance, finish mapping and name your rooms in Xiaomi Home. Select the correct floor before launching the controller. At startup Dust Vader tries to retrieve and verify the active floor from Xiaomi. If verification fails, Hunt may continue using the camera without map boundaries. Restart after changing floors.

### Model settings

The defaults work without environment variables. If you change any of these, set them before launching Dust Vader and restart the controller.

| Setting | When to use it |
| --- | --- |
| `OLLAMA_MODELS` | Point to the absolute folder used for your download. Otherwise Dust Vader checks the project’s `models/` directory, then `~/.ollama/models` if that directory is absent. |
| `VACUUM_QWEN_MODEL` | Select another installed vision model that accepts images and structured JSON, such as `qwen3-vl:8b-instruct`. Alternatives are unverified. Clear this setting to restore Qwen3.5. |
| `VACUUM_VISION_PROVIDER` | Leave at `auto` or try `cpu` if GPU startup fails. Windows uses DirectML by default. Explicit `directml`, `cuda` and `tensorrt` require compatible ONNX Runtime packages. NVIDIA support is experimental. |

## Troubleshooting

| Problem | What to do |
| --- | --- |
| Controller shows **NO ANSWER** | Stop the vacuum physically. Confirm it is stationary and retry **Stop** before issuing another command. |
| No reply during pairing | Check Xiaomi Home pairing, account region and local network access over UDP 54321. A guest network may isolate devices. |
| Wrong account or damaged connection file | Close the app. Back up `config.json` privately and move it out of the project folder before pairing again. |
| Desktop window fails to open | PySDL3 may download libraries on first use. Check access to GitHub. If needed, install [SDL3](https://github.com/libsdl-org/SDL/releases) and set `SDL_BINARY_PATH` to its folder. On Windows, check the [Visual C++ x64 runtime](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist). |
| Phone cannot connect or steer | Keep the desktop open. Check the current address, network and private firewall rules. After a connection gap, center both sticks before driving again. |
| No picture or recorded sound | Close other video sessions, check the bridge installation and choose **Refresh token and camera**. For recordings, enable **Use recordings** and wait for a live picture. |
| Hunt unavailable or slow | Check charge, wait for the station to finish, verify both vision models and confirm the Ollama download location. Allow time for the first model load. |
| Settings fail to save | Close the controller and back up `settings.json`. Check write access and correct malformed JSON while preserving any saved suction settings. |
| App freezes | Stop the vacuum physically first. Close any remaining bridge and Ollama processes started by Dust Vader before reopening it. |

## Privacy

The phone page uses HTTP. Anyone who can reach the desktop and has the full address can control the vacuum and view its camera. Use a trusted network. If the address was shared, close the controller, move `page_key.txt` to a private location and reopen the controller to generate a new address.

Keep credentials, QR codes, `config.json`, `settings.json`, `page_key.txt` and the maps and logs in `logs/` private. Xiaomi sign-in, camera authorization and map retrieval need internet access. Hunt processes images locally.

[Back to Dust Vader](../README.md) · [Third-party notices](../THIRD_PARTY_NOTICES.md)
