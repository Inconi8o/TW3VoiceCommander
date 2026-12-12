"""Push-to-talk: hold the talk key to talk, release to recognise.

The talk key is a setting (MCT page "Talk key"): Caps Lock (default), Right Alt, the ` ~ key, or mouse button 4 / 5.
Low-level hooks (WH_KEYBOARD_LL, WH_MOUSE_LL) see it go down/up and swallow it, so the game never gets it (and the
Caps Lock toggle state never changes). Injected events (our own key presses and clicks) are passed through.
The hook runs on its own thread with a message loop; callbacks are called on that thread and must return quickly.
"""
import ctypes
import threading
from ctypes import wintypes

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_KEYDOWN, WM_KEYUP, WM_SYSKEYDOWN, WM_SYSKEYUP = 0x0100, 0x0101, 0x0104, 0x0105
WM_XBUTTONDOWN, WM_XBUTTONUP = 0x020B, 0x020C
WM_QUIT = 0x0012
WM_APP_SYNC = 0x8001             # to the hook thread: install/remove the mouse hook for the current talk key
VK_CAPITAL = 0x14
LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01
# setting value -> ("key", virtual key) or ("mouse", XBUTTON number)
TALK_KEYS = {
    "caps": ("key", 0x14),          # Caps Lock
    "ralt": ("key", 0xA5),          # Right Alt
    "backquote": ("key", 0xC0),     # ` ~ (left of 1)
    "mouse4": ("mouse", 1),         # side button "back"
    "mouse5": ("mouse", 2),         # side button "forward"
}
TALK_KEY_NAMES = {"caps": "Caps Lock", "ralt": "Right Alt", "backquote": "the tilde key", "mouse4": "mouse button 4",
                  "mouse5": "mouse button 5"}

ULONG_PTR = ctypes.c_size_t
LRESULT = ctypes.c_ssize_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.CallNextHookEx.restype = LRESULT
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]


class CapsLockPTT:
    def __init__(self, on_press, on_release, key="caps"):
        self.on_press, self.on_release = on_press, on_release
        self.down = False
        self.enabled = True
        self.key = key if key in TALK_KEYS else "caps"
        self.focus_check = lambda: True          # set to bridge.game_focused by the program
        self._proc = HOOKPROC(self._hook)   # keep a reference: the hook must not be garbage collected
        self._mproc = HOOKPROC(self._mhook)
        self._hook_handle = None
        self._mhook_handle = None
        self._tid = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="tw3vc-ptt", daemon=True)

    def start(self):
        self._thread.start()
        self._ready.wait(5)
        if not self._hook_handle:
            raise OSError("SetWindowsHookExW failed: %d" % ctypes.get_last_error())

    def stop(self):
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        self._thread.join(2)

    def set_key(self, key):
        """Change the talk key (setting). A key held at that moment is released first."""
        if key in TALK_KEYS and key != self.key:
            if self.down:
                self.down = False
                self._safe(self.on_release)
            self.key = key
            if self._tid:
                user32.PostThreadMessageW(self._tid, WM_APP_SYNC, 0, 0)

    def _sync_mouse_hook(self):
        """The mouse hook sees every mouse move, so it is installed only while a mouse button is the talk key."""
        want = TALK_KEYS[self.key][0] == "mouse"
        if want and not self._mhook_handle:
            self._mhook_handle = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mproc, kernel32.GetModuleHandleW(None), 0)
        elif not want and self._mhook_handle:
            user32.UnhookWindowsHookEx(self._mhook_handle)
            self._mhook_handle = None

    def _focus_ok(self, pressed):
        """C2: the talk key works (and is swallowed) only while the game is the active window; a key that went down
        in the game is always seen up again, wherever the focus went meanwhile."""
        if not pressed:
            return self.down
        return self.down or self.focus_check()

    def _edge(self, pressed):
        if pressed and not self.down:            # ignore auto-repeat
            self.down = True
            self._safe(self.on_press)
        elif not pressed and self.down:
            self.down = False
            self._safe(self.on_release)

    def _hook(self, code, wparam, lparam):
        kind, vk = TALK_KEYS[self.key]
        if code == 0 and self.enabled and kind == "key":
            kb = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if kb.vkCode == vk and not (kb.flags & LLKHF_INJECTED) and \
                    self._focus_ok(wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)):
                if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    self._edge(True)
                elif wparam in (WM_KEYUP, WM_SYSKEYUP):
                    self._edge(False)
                return 1                         # swallow: the game never sees the talk key
        return user32.CallNextHookEx(self._hook_handle, code, wparam, lparam)

    def _mhook(self, code, wparam, lparam):
        kind, xb = TALK_KEYS[self.key]
        if code == 0 and self.enabled and kind == "mouse" and wparam in (WM_XBUTTONDOWN, WM_XBUTTONUP):
            ms = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            if (ms.mouseData >> 16) & 0xFFFF == xb and not (ms.flags & LLMHF_INJECTED) and \
                    self._focus_ok(wparam == WM_XBUTTONDOWN):
                self._edge(wparam == WM_XBUTTONDOWN)
                return 1
        return user32.CallNextHookEx(self._mhook_handle, code, wparam, lparam)

    @staticmethod
    def _safe(fn):
        try:
            fn()
        except Exception:                        # a callback error must never break the keyboard hook
            pass

    def _run(self):
        self._tid = kernel32.GetCurrentThreadId()
        self._hook_handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, kernel32.GetModuleHandleW(None), 0)
        self._sync_mouse_hook()
        self._ready.set()
        if not self._hook_handle:
            return
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_APP_SYNC:
                self._sync_mouse_hook()
        user32.UnhookWindowsHookEx(self._hook_handle)
        if self._mhook_handle:
            user32.UnhookWindowsHookEx(self._mhook_handle)
