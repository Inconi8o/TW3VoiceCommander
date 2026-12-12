"""Offline checks for tw3vc.commander (run: python -I tests/test_commander.py)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tw3vc.commander import Commander  # noqa: E402


def main():
    now = [100.0]
    c = Commander(clock=lambda: now[0])
    W = dict(verb="withdraw", unit="Infantry_1", target=None)
    H = dict(verb="halt", unit="Infantry_2", target=None)
    assert c.handle(dict(verb="confirm")) == ("ignored", None)
    assert c.handle(dict(verb="cancel")) == ("ignored", None)
    assert c.handle(None) == ("ignored", None)
    # player 2026-12-10: withdraw/retreat executes at once, no confirm step
    assert c.handle(W) == ("send", W)
    assert c.handle(dict(W, target="now")) == ("send", W)
    assert c.handle(dict(verb="confirm")) == ("ignored", None)          # a stray confirm does nothing
    assert c.handle(H) == ("send", H)
    assert c.handle(dict(verb="group", unit=None, target="3"))[0] == "send"
    assert c.handle(dict(verb="radio", unit=None, target="off"))[0] == "local"
    print("test_commander OK")


if __name__ == "__main__":
    main()
