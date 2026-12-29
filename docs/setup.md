# Setup and troubleshooting

[Windows quick start](../README.md#quick-start) · [Linux](#linux-desktop) · [Pairing](#pairing) · [Browser and gamepad](#driving-and-stopping) · [Camera](#camera-and-speaker) · [Voices](#optional-speech) · [Hunt](#hunt) · [Troubleshooting](#troubleshooting)

Start with manual driving. Once the desktop shows the vacuum’s battery level, choose which features to add.

| I want to… | What I need |
| --- | --- |
| Drive from the desktop | Xiaomi Robot Vacuum 5 Pro, Python 3.12 with Tk, the packages in `requirements.txt` and a local connection to the vacuum |
| Drive from a phone or desktop browser | The desktop controller running and a browser on the same trusted network |
| Watch live video | Xiaomi Home video access and the [camera bridge](#camera-and-speaker). Building the bridge requires Git and Go on Windows and Linux. |
| Hear [character voices](#optional-speech) through the vacuum’s speaker | A live camera connection and **Use character voices** enabled in the desktop app. English and Slovenian voice lines are included. |
| Play hide-and-seek | A live picture and the [Hunt models](#install-the-models) installed from the desktop app |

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
4. Wait for verification to finish. The app checks the selected vacuum on your network and automatically creates `config.json` after successful verification. Choose **Open controller**.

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

Use [the desktop controls](../README.md#driving), a gamepad or the browser. Holding forward can take the vacuum off the dock. Release forward to stop manual driving.

1. Leave the desktop controller open. Enter the address it shows in a **desktop or phone browser** on your trusted network.
2. Enter the eight letters and numbers beside the address. The controller generates a fresh code on every launch. After five failed attempts from one device, wait a minute.
3. Push the left stick up to drive or pull it down once to turn around. Move the right stick sideways to steer. A smaller push gives a shorter turn. The desktop app also supports a gamepad and D-pad. Browser gamepad access depends on browser permissions.
4. Choose **Show camera** for video and **Voice and volume** for playback controls. With a keyboard, use **WASD** or the arrow keys to drive, **H** for Hunt, **R** to return to the station and **Space** to stop. **V**, **L**, **B**, **N**, **T** and **Page Up / Down** work in the browser too.

[Phone controls](phone.png) · [Desktop browser controls](browser.png) · [Pairing screen](pair.png)

**Stop** takes priority over other commands. Confirm the vacuum is stationary before issuing another command. Closing a tab does not cancel Hunt or a return to the station. If the controller cannot confirm the stop, use the button on the vacuum. After a connection gap, center the sticks before driving again.

Account access, Wi-Fi recovery, downloads and model setup stay on the desktop under **F2**.

During manual departure the controller requests low suction and turns off carpet boost where supported. It tries to restore the previous settings when you send the vacuum home or exit normally after a confirmed stop. Keep `settings.json` until restoration succeeds.

## Camera and speaker

1. Enable video in Xiaomi Home, confirm you can see the live picture there, then close the phone video session.
2. Install [Git](https://git-scm.com/downloads) and [Go 1.26 or newer](https://go.dev/doc/install). On Linux also run `sudo apt install build-essential pkg-config libopus-dev`. Reopen the terminal and check `git --version` and `go version`.
3. With the controller closed, reopen **Security and connection**. Choose **Build camera and speaker bridge** and leave the panel open until it reports success.
4. Choose **Open controller** and wait for a live picture on the desktop. On the phone, tap **Show camera**.

The installer uses the go2rtc revision listed in [downloads.json](../downloads.json). The [speaker patch](../go2rtc/speaker.patch) targets that revision, so switching to another version can break the build or audio. Leave the revision unchanged for a normal installation. The existing bridge stays in place until the new build succeeds. Go is needed to build or rebuild the bridge. The controller uses the compiled executable during normal operation.

## Optional speech

During Hunt, the vacuum can speak as **Marvin**, **HAL 9000**, **HAL 9001**, **GLaDOS**, **Demon** or **Dusty**. Each character has prerecorded English and Slovenian lines for starting a game, searching, spotting someone, losing sight of them and catching up. The app plays these clips through the vacuum’s speaker. You don’t need to record anything.

1. In **Security and connection**, choose **Use character voices**.
2. Choose **Open controller** and wait for a live picture. The [camera bridge](#camera-and-speaker) also carries the audio.
3. While stopped, lower the volume with **Page Down**. Choose a character with **V**, select a language with **L** and press **T** to hear a sample.

| Key | What changes |
| --- | --- |
| V | Cycle through voice folders. Changing the voice does not change how the vacuum moves. |
| L | Language for the selected character |
| B | Time between lines, cycling through Normal, Chatty and Quiet |
| N | Turn character voices on or off during Hunt |
| Page Up / Page Down | Speaker volume in ten-point steps while stopped |

The browser also offers these controls under **Voice and volume**. To switch between character voices and the Xiaomi preview there, stop the vacuum first and keep the camera connected.

The speech button shows the current setting on the left and the action on the right. Choose **Use native test only** to turn off character voices and restore the default **T** preview of the vacuum’s installed Xiaomi voice.

<details>
<summary>See the connection panel with character voices enabled</summary>

![Security and connection with character voices enabled and a reminder to press T while stopped](security-recordings.png)

</details>

### Adding a voice or language

Create a folder under `hunt_voice` for the voice, then a subfolder for each language. Choose your own folder names. For example, to add a voice called Sky with French and German lines, use

```text
hunt_voice/
  Sky/
    French/
      start-1.wav
      search-1.wav
      search-2.wav
      spotted-1.wav
      lost-1.wav
      caught-1.wav
    German/
      search-1.wav
```

Save each clip as **16-bit mono PCM WAV**, preferably at **16 kHz**. Name it `event-number.wav` using a positive whole number starting at 1. Add more takes by changing the number. The controller picks a clip for the event and avoids immediate repeats when possible.

| File prefix | When the vacuum speaks |
| --- | --- |
| `start` | Hunt begins |
| `search` | It pauses to look around |
| `spotted` | It first finds someone nearby |
| `lost` | It loses sight of someone |
| `caught` | It catches up to someone |

Restart the desktop controller, choose the voice with **V**, the language with **L** and preview it with **T**. A single matching clip is enough. Unrecorded events stay silent. There is no script, subtitle file or movement profile to edit. Use only audio you have permission to use.

HAL 9000 and HAL 9001 have independent `hal9000` and `hal9001` folders. Their Slovenian clips are identical copies. Replacing one pack leaves the other intact.

## Hunt

Hunt is experimental. Stay close, block access to stairs and keep people and pets clear of the vacuum’s path. The camera can miss people, misjudge distances or mistake a closed door for an opening.

### Install the models

For **Qwen3.5 9B** running alongside YOLOX-S and Depth Anything V2 Small, plan for about 16 GB of RAM, 10 GB of free disk space and a recent GPU with roughly 10 GB of available video memory. These are planning estimates. A smaller vision model can reduce memory needs and a larger one may need more memory and disk space. Check that the [camera](#camera-and-speaker) works first.

1. Press **F2** to open **Security and connection**. To use your own model, [select it first](#model-settings) to skip the Qwen download.
2. Choose **Install Hunt models**. Confirm and keep the window open until the installation finishes. On x64 Windows and Linux this installs the [llama.cpp runtime](https://github.com/ggml-org/llama.cpp/releases/tag/b13799), YOLOX-S for person detection and Depth Anything V2 Small for distance estimates. The default [Qwen3.5 9B model](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF) and its vision projector add about 6.6 GB. Setup installs Vulkan and checks for a compatible NVIDIA GPU. When detected, it also downloads about 670 MB for CUDA. Existing users can choose **Install Hunt models** again to add CUDA without downloading their models again.
3. Choose **Open controller**. Dust Vader starts [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) on this computer’s loopback interface and checks the selected model with a blank picture. It keeps the model loaded between hunts and closes it on exit. You do not need to start a separate service.

[downloads.json](../downloads.json) lists the sources and SHA-256 checksums. The installer verifies each download before installing it. It keeps existing GGUF pairs and checks their file headers. To retry an incomplete installation, close the controller and move the affected folder (`models/llama.cpp/`, `models/llama.cpp-cuda/` or `models/qwen3.5-9b/`) aside. For a failed ONNX check, move the affected `.onnx` file beside `drive.py` to a backup folder. Then choose **Install Hunt models** again.

### Start and stop

Wait for the model to load, a live picture and an idle or docked vacuum with **more than 20% battery**. Press **H** or choose **Hunt** in the browser. The vacuum can leave the dock immediately. Press **Space** or choose **Stop** to end the session. Use **R** or **Return to station** to send it home.

### Sighting and recovery

Patrol checks possible sightings, searches nearby rooms and looks back toward the last place it saw someone. It cannot identify a particular person.

For room guidance, finish mapping and name your rooms in Xiaomi Home. Select the correct floor before launching the controller. At startup Dust Vader tries to retrieve and verify the active floor from Xiaomi. If verification fails, Hunt may continue using the camera without map boundaries. Restart after changing floors.

### Model settings

With the vacuum stopped, press **F2** and choose **Hunt model settings**. Changes are saved in `settings.json` beside `drive.py` and take effect when the controller opens. The separate `config.json` file holds the vacuum connection.

![Desktop settings for the model folder, inference device and ONNX provider](model-settings.png)

**To add a model**, create a folder such as `models/my-vision-model/`. Put a [llama.cpp-compatible vision model](https://github.com/ggml-org/llama.cpp/blob/master/docs/multimodal.md) in it as `model.gguf` and its matching vision projector as `mmproj.gguf`. The projector lets the model read camera frames. A text-only model cannot do this. Use a model that supports structured JSON answers.

- **Vision-language model folder** — Select the folder from the list or choose **Browse** for a folder elsewhere. Choose **Save**, then **Install Hunt models** if you still need the runtime or either ONNX model. **Defaults** and **Save** restore Qwen3.5 9B and automatic device selection.
- **Vision device** — Leave `auto` selected. It tries the installed NVIDIA CUDA runtime first and falls back to the Vulkan build if CUDA fails to start or process the test picture. AMD and Intel GPUs use Vulkan. To force a device, select `CUDA0` or a Vulkan device such as `Vulkan0`. These choices disable automatic fallback. Save and run **Install Hunt models** if the selected runtime is missing. CPU inference can exceed Hunt’s time limits.
- **ONNX provider** — Controls person detection and depth estimation. Start with `auto`. Windows normally uses DirectML. Try `cpu` if GPU startup fails. Explicit `directml`, `cuda` or `tensorrt` settings need a compatible ONNX Runtime. These settings are separate from Qwen’s device. Leave this provider at `auto` to use CUDA for Qwen alone.

Automatic CUDA installation checks the first GPU reported by `nvidia-smi` for [driver branch 580 or newer](https://docs.nvidia.com/deploy/cuda-compatibility/minor-version-compatibility.html) and [compute capability 7.5 or newer](https://developer.nvidia.com/blog/?p=104118). If the check fails, setup keeps Vulkan. You can use **Install Hunt models** again after updating your driver.

Driving, video and voice previews work without the Hunt models. If no ONNX provider is saved, the controller also accepts `VACUUM_VISION_PROVIDER` from the environment.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| Controller shows **NO ANSWER** | Stop the vacuum physically. Confirm it is stationary and retry **Stop** before issuing another command. |
| No reply during pairing | Check Xiaomi Home pairing, account region and local network access over UDP 54321. A guest network may isolate devices. |
| Wrong account or damaged connection file | Close the app. Back up `config.json` privately and move it out of the project folder before pairing again. |
| Desktop window fails to open | PySDL3 may download libraries on first use. Check access to GitHub. If needed, install [SDL3](https://github.com/libsdl-org/SDL/releases) and set `SDL_BINARY_PATH` to its folder. On Windows, check the [Visual C++ x64 runtime](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist). |
| Browser cannot connect or steer | Keep the desktop open. Check the current address, network and private firewall rules. After a connection gap, center both sticks before driving again. |
| No picture or character voices | Close other video sessions, check the bridge installation and choose **Refresh token and camera**. For speech, choose **Use character voices** and wait for a live picture. |
| Hunt unavailable or slow | Check charge, wait for the station to finish, allow time for the model to load and try again. Check the selected GGUF pair and device in **Hunt model settings** and review `logs/ai.log` for loading errors. |
| Settings fail to save | Close the controller and back up `settings.json`. Check write access and correct malformed JSON while preserving any saved suction settings. |
| App freezes | Stop the vacuum physically first. Close any remaining bridge and `llama-server` processes started by Dust Vader before reopening it. |

## Privacy

The browser page uses HTTP on your local network. Pair only on a trusted network. Anyone who obtains the pairing code and can reach the controller can drive and watch video. Close and reopen the desktop controller to invalidate all browser sessions and generate a new code. The app does not save the pairing code to disk.

Keep credentials, QR codes, `config.json`, `settings.json` and the maps and logs in `logs/` private. Xiaomi sign-in, camera authorization and map retrieval need internet access. Hunt processes images locally.

[Back to Dust Vader](../README.md) · [Third-party notices](../THIRD_PARTY_NOTICES.md)
