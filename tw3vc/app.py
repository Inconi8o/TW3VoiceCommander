"""tw3vc/app.py - TW3VoiceCommander (TW3VC) voice program: push-to-talk, recognition, orders to the battle mod.

Hold the talk key (Caps Lock unless changed in the MCT settings), speak a command, release. The phrase goes to the battle mod through the bridge and the reply is
spoken in the faction voice. Runs across battles until stopped (Ctrl+C), or with --once until the first battle ends.
Log: %TEMP%\\tw3vc.log

Usage: TW3VC.exe, or .venv\\Scripts\\python.exe -I tools\\tw3vc.py [--once] [--no-radio] [--ipc DIR] [--no-process-check]
                                                       [--inject FILE]
--inject FILE replaces mic and push-to-talk with a script (dry runs). Lines:
  wait <phase>      wait until roster phase is <phase> (e.g. Deployed)
  sleep <seconds>
  say <words>       as if recognised
"""
import argparse
import os
import sys
import threading
import time

if getattr(sys, "frozen", False):          # TW3VC.exe (PyInstaller): data files sit next to the exe
    ROOT = os.path.dirname(sys.executable)
else:                                       # repo: tw3vc/app.py -> repo root
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from tw3vc.bridge import Bridge, default_ipc  # noqa: E402
from tw3vc.daemon import Daemon  # noqa: E402

MODEL = os.path.join(ROOT, "models", "vosk-model-small-en-us-0.15")
LOGF = None


def log(msg):
    line = "%s %s" % (time.strftime("%H:%M:%S"), msg)
    print(line, flush=True)
    LOGF.write(line + "\n")
    LOGF.flush()


class ScriptVoice:
    """Stands in for tw3vc.voice.Voice in dry runs: feeds scripted phrases to the daemon."""

    def __init__(self, path):
        self.lines = [l.strip() for l in open(path, encoding="utf-8") if l.strip() and not l.startswith("#")]
        self.daemon = None
        self.done = threading.Event()
        self.device_name = "script"

    def set_phrases(self, phrases):
        self.n_phrases = len(phrases)

    def start(self):
        threading.Thread(target=self._run, name="tw3vc-script", daemon=True).start()

    def stop(self):
        pass

    def _run(self):
        for line in self.lines:
            op, _, arg = line.partition(" ")
            if op == "wait":
                while self.daemon.phase != arg:
                    time.sleep(0.1)
            elif op == "sleep":
                time.sleep(float(arg))
            elif op == "say":
                n = self.daemon.handled
                log("INJECT say=[%s]" % arg)
                self.daemon.on_result(arg, dict(latency_ms=0, held_s=0))
                while self.daemon.handled == n:
                    time.sleep(0.05)
        self.done.set()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--no-radio", action="store_true")
    ap.add_argument("--ipc", default=default_ipc())
    ap.add_argument("--no-process-check", action="store_true")
    ap.add_argument("--inject")
    a = ap.parse_args()
    log("DAEMON start ipc=%s once=%s radio=%s inject=%s" % (a.ipc, a.once, not a.no_radio, a.inject))
    radio = None
    if not a.no_radio:
        from tw3vc.radio import Radio
        radio = Radio(log=log)
        radio.start()
    bridge = Bridge(a.ipc, log=log, process_check=(lambda: True)) if a.no_process_check else Bridge(a.ipc, log=log)
    ptt = None
    if a.inject:
        voice = ScriptVoice(a.inject)
    else:
        from tw3vc.voice import Voice
        voice = Voice(MODEL, None, log=log)
    d = Daemon(bridge, voice, radio, log=log)
    if a.inject:
        voice.daemon = d
    else:
        from tw3vc.ptt import CapsLockPTT, TALK_KEY_NAMES
        from tw3vc.settings import save_opts
        voice.on_result = d.on_result
        def press():
            voice.press()
            d.ptt_event(True)

        def release():
            voice.release()
            d.ptt_event(False)
        ptt = CapsLockPTT(press, release, key=bridge.opts.get("talk_key", "caps"))
        d.ptt, d.save_opts = ptt, save_opts
        if not a.no_process_check:              # talk key only while the game is the active window (C2)
            from tw3vc.bridge import game_focused
            ptt.focus_check = game_focused
    voice.start()
    if ptt:
        ptt.start()
    key_name = TALK_KEY_NAMES.get(bridge.opts.get("talk_key"), "Caps Lock") if ptt else "the talk key"
    from tw3vc import __version__
    log("TW3VC version %s" % __version__)
    print("\n  TW3VoiceCommander %s is listening. Hold %s to talk (change it in the game: Mods > MCT >"
          " TW3VoiceCommander). Close this window to stop.\n" % (__version__, key_name), flush=True)
    seen_session = False
    try:
        while True:
            d.tick()
            if d.state in ("ready", "busy"):
                seen_session = True
            if a.once and seen_session and d.state == "ended":
                break
            if a.inject and voice.done.is_set() and a.once is False:
                break
            time.sleep(0.1)
    except KeyboardInterrupt:
        log("DAEMON interrupted")
    finally:
        if ptt:
            ptt.stop()
        voice.stop()
        if radio:
            time.sleep(1.5)        # let the last reply finish
            radio.stop()
        log("DAEMON stop handled=%d" % d.handled)
    return 0


def run():
    """Main with plain-words errors: a double-clicked TW3VC.exe window must not just vanish."""
    try:
        if not os.path.isdir(MODEL):
            print("\n  TW3VC cannot find its speech model folder:\n    %s\n  Keep TW3VC.exe in the folder it came in"
                  " (with the 'models' folder next to it).\n" % MODEL)
            code = 2
        else:
            code = main()
    except Exception as e:                       # e.g. no microphone
        log("FATAL %r" % (e,))
        print("\n  TW3VC stopped: %s\n  Check that a microphone is plugged in and allowed in Windows Settings >"
              " Privacy > Microphone (\"Let desktop apps access your microphone\").\n  Details are in %s\n"
              % (e, LOGF.name))
        code = 1
    if getattr(sys, "frozen", False) and code:
        input("  Press Enter to close this window.")
    return code


def entry():
    global LOGF
    LOGF = open(os.path.join(os.environ.get("TEMP", "."), "tw3vc.log"), "a", encoding="utf-8")
    return run()
