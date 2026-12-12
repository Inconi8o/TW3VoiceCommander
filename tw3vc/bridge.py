"""Bridge to the in-game Lua mod (tw3vc_main.lua): session, liveness, roster, command spool, ACKs.

Liveness (Phase 0 exit gate condition 1):
  ready        heartbeat fresher than SOFT_STALL_S
  busy         no heartbeat for SOFT_STALL_S..HARD_EXPIRY_S while Warhammer3.exe runs: commands are held
  ended        state=closed, a new session_id, Warhammer3.exe gone, or no heartbeat for HARD_EXPIRY_S
  none         no session file yet (never "ended")
"""
import ctypes
import os
import time
from ctypes import wintypes

END = "END_PACKET\n"
SOFT_STALL_S = 3.0
HARD_EXPIRY_S = 25.0
GAME_EXE = "warhammer3.exe"


from tw3vc.settings import DEFAULT_OPTS, load_opts  # noqa: E402  (the MCT page settings, as strings)


def default_ipc():
    return os.path.join(os.environ.get("LOCALAPPDATA", ""), "TW3VC", "ipc")


def read_packet(path):
    """Open, read, close at once. Returns dict, 'partial', or None (missing)."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    text = raw.decode("ascii", "replace")
    if not text.endswith("\n" + END):
        return "partial"
    return dict(l.split("=", 1) for l in text.split("\n") if "=" in l)


def game_running():
    """True if a Warhammer3.exe process exists (Win32 EnumProcesses + image name)."""
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    arr = (wintypes.DWORD * 4096)()
    needed = wintypes.DWORD()
    if not psapi.EnumProcesses(ctypes.byref(arr), ctypes.sizeof(arr), ctypes.byref(needed)):
        return True  # unknown: do not end a session on a failed check
    buf = ctypes.create_unicode_buffer(1024)
    for pid in arr[: needed.value // ctypes.sizeof(wintypes.DWORD)]:
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            size = wintypes.DWORD(len(buf))
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                if os.path.basename(buf.value).lower() == GAME_EXE:
                    return True
        finally:
            k32.CloseHandle(h)
    return False


def game_focused():
    """True if the foreground window belongs to Warhammer3.exe (Gemini release condition C2: no modifier keys,
    clicks or talk-key swallowing while the player is in another program). Unknown -> True (do not block play)."""
    try:
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u32.GetForegroundWindow.restype = wintypes.HWND
        k32.OpenProcess.restype = wintypes.HANDLE
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = k32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return True
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if not k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return True
            return os.path.basename(buf.value).lower() == GAME_EXE
        finally:
            k32.CloseHandle(h)
    except Exception:
        return True


def parse_units(v):
    out = []
    for item in (v or "").split(","):
        parts = item.split(":")
        if len(parts) == 3:
            out.append(dict(cs=parts[0], cls=parts[1], state=parts[2]))
    return out


class Bridge:
    def __init__(self, ipc=None, log=print, process_check=game_running):
        self.ipc = ipc or default_ipc()
        self.log = log
        # the battle script cannot create folders (Lua io only), so the IPC folder is made here; the mod retries its
        # session every 5 s, so starting this program after the battle has loaded still connects
        os.makedirs(self.ipc, exist_ok=True)
        self.process_check = process_check
        self.sid = None
        self.next_id = 1
        self.hb = None
        self.hb_time = 0.0
        self.opts = load_opts()          # the player's settings (MCT page): last saved, then each heartbeat
        self.state = "none"
        self.stale_sid = None
        self._last_proc_check = 0.0
        self._proc_ok = True
        self.start_time = time.time()
        sess = os.path.join(self.ipc, "session_active.txt")
        try:
            if os.path.getmtime(sess) < self.start_time - 1.0:
                kv = read_packet(sess)
                self.stale_sid = kv.get("session_id") if isinstance(kv, dict) else None
        except OSError:
            pass

    # -- session ---------------------------------------------------------------
    def poll(self):
        """Refresh session state; returns one of none/ready/busy/ended."""
        now = time.time()
        kv = read_packet(os.path.join(self.ipc, "session_active.txt"))
        if isinstance(kv, dict):
            sid = kv.get("session_id")
            if sid and sid != self.stale_sid and sid != self.sid and kv.get("state") != "closed":
                if self.sid is not None and self.state != "ended":
                    self._end("new_session")
                self.sid, self.next_id, self.hb, self.hb_time = sid, 1, None, now
                self.state = "ready"
                self._proc_ok, self._last_proc_check = True, 0.0   # re-check the process for the new session
                self.log("SESSION start sid=%s mod_version=%s" % (sid, kv.get("mod_version")))
            if sid == self.sid and self.state != "ended":
                self.opts = {k: kv.get("opt_" + k, v) for k, v in DEFAULT_OPTS.items()}
                if kv.get("hb_seq") != self.hb:
                    self.hb, self.hb_time = kv.get("hb_seq"), now
                if kv.get("state") == "closed":
                    self._end("closed")
        if self.sid is None or self.state == "ended":
            return self.state
        if now - self._last_proc_check >= 1.0:
            self._last_proc_check = now
            self._proc_ok = self.process_check()
        if not self._proc_ok:
            self._end("game_exited")
        elif now - self.hb_time >= HARD_EXPIRY_S:
            self._end("heartbeat_expired")
        elif now - self.hb_time >= SOFT_STALL_S:
            if self.state != "busy":
                self.log("SESSION busy (no heartbeat %.1fs)" % (now - self.hb_time))
            self.state = "busy"
        else:
            if self.state == "busy":
                self.log("SESSION ready again")
            self.state = "ready"
        return self.state

    def _end(self, why):
        self.log("SESSION end sid=%s why=%s" % (self.sid, why))
        self.state = "ended"
        self.stale_sid = self.sid
        self.cleanup_orphans()

    def cleanup_orphans(self):
        if not self.sid:
            return
        for name in os.listdir(self.ipc):
            if name.startswith(("cmd_%s_" % self.sid, "ack_%s_" % self.sid)):
                try:
                    os.remove(os.path.join(self.ipc, name))
                except OSError:
                    pass

    # -- roster ----------------------------------------------------------------
    def roster(self):
        kv = read_packet(os.path.join(self.ipc, "roster.txt"))
        if not isinstance(kv, dict) or kv.get("session_id") != self.sid:
            return None
        return dict(seq=kv.get("roster_seq"), phase=kv.get("phase"), paused=kv.get("paused") == "true",
                    friendly=parse_units(kv.get("friendly")), hostile=parse_units(kv.get("hostile")),
                    hidden=int(kv.get("hostile_hidden", "0") or 0), subculture=kv.get("subculture", "unknown"))

    # -- commands --------------------------------------------------------------
    def send_batch(self, cmds, timeout=None):
        """Write several commands at once (Lua handles up to 4 per tick, in id order), then wait for every ACK.
        cmds: list of (verb, unit, target). Returns a list of ACK dicts / local rejections in the same order."""
        state = self.poll()
        if state != "ready":
            return [dict(status="held", reason="session_" + state) for _ in cmds]
        ids = []
        for verb, unit, target in cmds:
            ids.append(self._write(verb, unit, target, False))
        deadline = time.time() + (timeout if timeout is not None else 3.0 + 1.5 * len(cmds))
        out = {}
        while len(out) < len(ids) and time.time() < deadline:
            for cid in ids:
                if cid not in out:
                    r = self._take_ack(cid)
                    if r is not None:
                        out[cid] = r
            time.sleep(0.02)
        return [out.get(cid, dict(status="timeout", reason="no_ack")) for cid in ids]

    def _write(self, verb, unit, target, follow):
        cid = self.next_id
        self.next_id += 1
        body = "version=1\nsession_id=%s\ncmd_id=%d\nverb=%s\n" % (self.sid, cid, verb)
        if unit:
            body += "unit=%s\n" % unit
        if target:
            body += "target=%s\n" % target
        if follow:                      # camera follows only when asked (player 2026-12-09)
            body += "follow=1\n"
        body += END
        tmp = os.path.join(self.ipc, "cmd_%s_%d.tmp" % (self.sid, cid))
        with open(tmp, "wb") as fh:
            fh.write(body.encode("ascii"))
        os.replace(tmp, os.path.join(self.ipc, "cmd_%s_%d.txt" % (self.sid, cid)))
        return cid

    def _take_ack(self, cid):
        ack_path = os.path.join(self.ipc, "ack_%s_%d.txt" % (self.sid, cid))
        r = read_packet(ack_path)
        if not isinstance(r, dict):
            return None
        try:
            os.remove(ack_path)
        except OSError:
            pass
        if r.get("session_id") != self.sid or r.get("cmd_id") != str(cid):
            return dict(status="rejected", reason="ack_mismatch")
        return r

    def send(self, verb, unit=None, target=None, follow=False, timeout=3.0):
        """Write one command (tmp -> txt) and wait for its ACK. Returns the ACK dict or a local rejection."""
        state = self.poll()
        if state != "ready":
            return dict(status="held", reason="session_" + state)
        cid = self._write(verb, unit, target, follow)
        deadline = time.time() + timeout
        while time.time() < deadline:
            r = self._take_ack(cid)
            if r is not None:
                return r
            time.sleep(0.02)
        return dict(status="timeout", reason="no_ack")
