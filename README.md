# TW3VoiceCommander (TW3VC)

Voice orders for Total War: WARHAMMER III battles. Hold a key, say an order, let go: your units obey and a radio
voice answers. *"Infantry one, attack enemy cavalry two." "All archers, fire at will." "Game pause."*

This page hosts **TW3VC.exe**, the voice program, and the source code of both parts. The in-game part is the Steam Workshop mod [TW3VoiceCommander](https://steamcommunity.com/sharedfiles/filedetails/?id=3854141797).

## Download

**[Latest release](../../releases/latest)**: `TW3VC_v1.0.0.zip`. Unzip anywhere, double-click `TW3VC.exe`.
The full guide and command list are in `README.txt` inside the zip.

## Privacy and safety

- 100% offline speech recognition (Vosk). Nothing you say is recorded or sent anywhere.
- No internet access, no telemetry.
- No memory editing, no DLL injection, no game files changed.
- Single-player only: the mod switches itself off in multiplayer.
- The talk key is acted on only while the game window is in front; typing is never recorded.

TW3VC.exe is not code-signed, so Windows SmartScreen asks once: click **More info**, then **Run anyway**.
Check your download against the SHA-256 checksum on the release page and the VirusTotal scan linked there.

Tested in custom battles. Campaign battles (reinforcements, sieges) are experimental in 1.0.0.

## Source code

The code here is the code of release 1.0.0.

- `tw3vc/`: the voice program (Python). `voice.py` is the microphone and speech recognition, `ptt.py` the talk key,
  `bridge.py` the link to the game (small text files in `%LOCALAPPDATA%\TW3VC\ipc`).
- `src/script/`: the in-game part (Lua), as it is inside the Workshop mod `tw3vc.pack`.
- `tests/`: offline checks, for example `python -I tests/test_grammar.py`.
- `packaging/`: builds `TW3VC.exe`.

Some comments mention development notes (`docs/...`) that are not published.

**Run it from source** (Windows, 64-bit Python 3.10), in a command prompt in this folder:

1. `py -3.10 -m venv .venv`
2. `.venv\Scripts\python.exe -m pip install -r requirements.txt`
3. Download `vosk-model-small-en-us-0.15` from <https://alphacephei.com/vosk/models> and unzip it into a folder named
   `models`, so that you have `models\vosk-model-small-en-us-0.15\am` and so on.
4. Double-click `Start TW3VC.bat`.

**Build TW3VC.exe:** do steps 1 to 3, then
`.venv\Scripts\python.exe -m pip install -r requirements-build.txt` and
`.venv\Scripts\python.exe -I packaging\build_exe.py`. The result is in `dist\TW3VC`. Its checksum will differ from
the released file, because each build is slightly different.

## Licences

The TW3VC source code is under the MIT License (see `LICENSE`).

TW3VC uses free software: Vosk and its English model (Apache 2.0), Python, NumPy, sounddevice / PortAudio and
others; see `THIRD_PARTY_LICENSES.txt` in the zip.

TW3VoiceCommander is an independent, fan-made mod and companion app. It is not affiliated with, endorsed by, or
supported by Creative Assembly, SEGA, or Games Workshop.
