"""Build dist/TW3VC (TW3VC.exe + _internal + models) with PyInstaller.

Run from the repo with the build venv:  .venv-build\\Scripts\\python.exe -I packaging\\build_exe.py
(.venv-build: vosk 0.3.45, sounddevice 0.5.6, numpy 2.2.6, pyinstaller). The repo path holds no user name, so none
ends up in the exe. Afterwards the build is scanned for the given private strings (--private, comma separated).
"""
import argparse
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL = "vosk-model-small-en-us-0.15"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--private", default="", help="comma separated strings that must not appear in the build")
    a = ap.parse_args()
    os.chdir(ROOT)
    for d in ("build", os.path.join("dist", "TW3VC")):
        shutil.rmtree(d, ignore_errors=True)
    subprocess.check_call([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--console",
                           "--name", "TW3VC", "--paths", ROOT, "--collect-all", "vosk",
                           "--collect-submodules", "tw3vc", "--exclude-module", "tkinter",
                           "--exclude-module", "unittest", "--workpath", "build", "--distpath", "dist",
                           "--specpath", "build", os.path.join("packaging", "tw3vc_entry.py")])
    shutil.copytree(os.path.join("models", MODEL), os.path.join("dist", "TW3VC", "models", MODEL))
    bad = [s.encode().lower() for s in a.private.split(",") if s]
    hits = []
    for dp, _, fns in os.walk(os.path.join("dist", "TW3VC")):
        for fn in fns:
            p = os.path.join(dp, fn)
            with open(p, "rb") as f:
                data = f.read().lower()
            hits += ["%s: %s" % (p, s.decode()) for s in bad if s in data]
    print("\n".join(hits) if hits else "private-string scan: clean")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
