"""Entry script for TW3VC.exe (PyInstaller). Not named tw3vc.py: that would shadow the tw3vc package."""
import sys

from tw3vc.app import entry

if __name__ == "__main__":
    sys.exit(entry())
