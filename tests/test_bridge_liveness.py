"""Liveness tiers of tw3vc.bridge.Bridge (ready / busy / ended) with a fake session file and process check.
Run: python -I tests/test_bridge_liveness.py"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tw3vc.bridge as eb  # noqa: E402


def main():
    ipc = tempfile.mkdtemp(prefix="evc_live_")
    eb.SOFT_STALL_S, eb.HARD_EXPIRY_S = 0.6, 1.5

    def write(sid, hb, state="ready"):
        with open(os.path.join(ipc, "session_active.txt"), "w", newline="") as fh:
            fh.write("version=1\nsession_id=%s\nstate=%s\nhb_seq=%d\nEND_PACKET\n" % (sid, state, hb))

    alive = [True]
    b = eb.Bridge(ipc, log=lambda m: None, process_check=lambda: alive[0])
    write("1_1", 1)
    r = [b.poll()]
    time.sleep(0.8)
    r.append(b.poll())                       # busy
    write("1_1", 2)
    r.append(b.poll())                       # ready again
    time.sleep(1.7)
    r.append(b.poll())                       # heartbeat expired
    write("2_5", 1)
    r.append(b.poll())                       # new session
    open(os.path.join(ipc, "cmd_2_5_9.txt"), "w").close()
    alive[0] = False
    b._last_proc_check = 0
    r.append(b.poll())                       # game exited
    orphans = [f for f in os.listdir(ipc) if f.startswith("cmd_")]
    write("3_7", 1)
    alive[0] = True
    r.append(b.poll())                       # next battle
    write("3_7", 2, "closed")
    r.append(b.poll())                       # closed
    assert r == ["ready", "busy", "ready", "ended", "ready", "ended", "ready", "ended"], r
    assert orphans == [], orphans
    print("test_bridge_liveness OK")


if __name__ == "__main__":
    main()
