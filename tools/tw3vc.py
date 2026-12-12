"""Starts the TW3VoiceCommander voice program from the repo (the code is in tw3vc/app.py; TW3VC.exe uses
packaging/tw3vc_entry.py). Usage: .venv\\Scripts\\python.exe -I tools\\tw3vc.py [options, see tw3vc/app.py]"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tw3vc.app import entry  # noqa: E402

if __name__ == "__main__":
    sys.exit(entry())
