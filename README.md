# Dust Vader

Drive a Xiaomi Robot Vacuum 5 Pro from your phone or desktop, watch the floor-level camera, or play hide-and-seek with local AI.

- **Hunt is experimental.** Patrol checks side doors, remembers recent routes and looks where it last saw you. Pounce adds one short feint per confirmed sighting.
- **Drive manually** with a keyboard, gamepad or [phone](docs/phone.png). No AI models are needed.
- **Pick a voice.** Six characters have [recorded reactions](docs/setup.md#optional-speech) in English and Slovenian.

![Desktop dashboard cycling through simulated Patrol states](docs/patrol.gif)

*Simulated dashboard and phone data. Only the Xiaomi Robot Vacuum 5 Pro (`xiaomi.vacuum.ov21gl`) is supported. Windows x64 has offline test coverage. Linux is untested.*

## Quick start

For Windows, install [Python 3.12](https://www.python.org/downloads/windows/) with Tk and the Python launcher. Pair your vacuum in Xiaomi Home and connect your computer to the same network.

1. Choose **Code → Download ZIP** on GitHub and extract the archive to a private, writable folder.
2. Open PowerShell in the folder containing `drive.py` and run

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\.venv\Scripts\python.exe security_panel.py
   ```

3. Select your region, choose **Connect vacuum**, then scan and approve the QR code in Xiaomi Home.
4. Choose **Open controller**. To drive from your phone, open the private address shown in the desktop window.

To launch again, run `.\.venv\Scripts\python.exe drive.py`. The app requests **100% speaker volume** at startup. The display shows the device reading or `?` when unavailable. Use Page Down while stopped to lower it.

[Add the camera and speaker](docs/setup.md#camera-and-speaker) · [Set up Hunt](docs/setup.md#hunt) · [Manual pairing](docs/setup.md#pairing) · [Troubleshooting](docs/setup.md#troubleshooting)

## Controls

| Key | Action |
| --- | --- |
| **Space** | **Stop** |
| W / ↑ · A / ← · D / → | Hold to drive or turn, release to stop |
| S / ↓ | Turn around |
| H | Return to dock |
| M · G | Select Patrol or Pounce · Start or stop Hunt |
| V · L · B · N | Character · Language · Talk frequency · Hunt speech on/off |
| T · Page Up / Down | Test sound · Adjust volume while stopped |
| F2 · Esc | Connection settings, exit |

## Safety and privacy

Hunt and manual forward can leave the dock. Stay nearby, block stairs and keep the path clear. **Space** requests a stop. If it is unconfirmed, use the robot’s button. Detection, clearance and room coverage are estimates.

Anyone with the phone page’s HTTP address can drive and view the camera. Use a trusted network and keep the address, credentials, maps and logs private. Xiaomi sign-in, camera authorization and map retrieval need internet access.

[Setup and troubleshooting](docs/setup.md) | [MIT license](LICENSE) | [Third-party notices](THIRD_PARTY_NOTICES.md)
