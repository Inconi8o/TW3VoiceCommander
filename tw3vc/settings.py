"""The player's settings (MCT page "TW3VoiceCommander", script/mct/settings/tw3vc.lua).

The battle mod reads them in game and sends them with every heartbeat (session_active opt_*). The last values seen
are kept in %LOCALAPPDATA%\\TW3VC\\settings.json ("opts"), so the talk key and voice apply from program start,
before any battle. Values are strings, as in the heartbeat.
"""
import json
import os

DEFAULT_OPTS = dict(enabled="1", confirm="voice", voice="race", friendly_badges="always", enemy_badges="always",
                    talk_key="caps", camera_follow="off", camera_distance="close")


def settings_path():
    return os.path.join(os.environ.get("LOCALAPPDATA", "."), "TW3VC", "settings.json")


def _read():
    try:
        with open(settings_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_opts():
    saved = _read().get("opts") or {}
    return {k: str(saved.get(k, v)) for k, v in DEFAULT_OPTS.items()}


def save_opts(opts):
    """Merge into settings.json (other keys, e.g. the radio's "radio_on", are kept)."""
    try:
        data = _read()
        data["opts"] = dict(opts)
        os.makedirs(os.path.dirname(settings_path()), exist_ok=True)
        tmp = settings_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, settings_path())
        return True
    except OSError:
        return False
