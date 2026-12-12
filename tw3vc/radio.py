"""Radio replies (P1.3): Windows SAPI speech -> radio filter -> winsound, all local.

- One long-lived PowerShell process hosts System.Speech, so each new chunk renders in ~0.1-0.3 s.
- Each chunk (a callsign, "engaging", ...) is rendered once to %LOCALAPPDATA%\\TW3VC\\radio\\ and reused.
- A reply = chunks joined with short gaps, led by a short silence (headset wake-up). The radio effect
  (300-3000 Hz band, overdrive, hiss, squelch) is off by default (RADIO_FX). Replies play one at a time on a worker thread; replies queued behind the one playing are
  dropped in favour of the newest.
"""
import hashlib
import io
import json
import os
import queue
import subprocess
import tempfile
import threading
import time
import wave
import winsound

import numpy as np

RATE = 22050
VOICE = "Microsoft David Desktop"
SPEED = 1                    # SAPI rate -10..10 (the "human" preset)

# Faction voice presets (player 2026-12-09: the reply voice should sound like the faction you play).
# rate: SAPI speed; k: resample factor after synthesis (<1 deeper and slower, >1 higher and quicker; the SAPI rate
# compensates so the pace stays natural); the rest is texture applied in compose().
PRESETS = {
    "human":     dict(rate=1, k=1.00),
    "orc":       dict(rate=4, k=0.76, drive=3.5, ring=(55, 0.25)),
    "dwarf":     dict(rate=2, k=0.90, drive=1.6),
    "elf":       dict(rate=0, k=1.05, reverb=0.25),
    # player: vampires are dark-hearted aristocrats, not robots -> deep, unhurried, smooth, stone hall, cold breath
    "undead":    dict(rate=0, k=0.88, reverb=0.32, hall=1.6, breath=0.10),
    "chaos":     dict(rate=5, k=0.70, drive=2.5, ring=(40, 0.35), comb=(0.05, 0.35)),
    "skaven":    dict(rate=-1, k=1.28, drive=2.0, hiss=0.02),
    "lizardmen": dict(rate=2, k=0.88, drive=1.4, reverb=0.3, sss=2.5),       # snake hiss on s-sounds
}
# subculture code (wh*_sc_<code>_...) -> preset
SUBCULTURE = {
    "grn": "orc", "ogr": "orc",
    "dwf": "dwarf", "chd": "dwarf",
    "hef": "elf", "def": "elf", "wef": "elf",
    "vmp": "undead", "tmb": "undead", "cst": "undead",
    "chs": "chaos", "dae": "chaos", "kho": "chaos", "nur": "chaos", "sla": "chaos", "tze": "chaos", "bst": "chaos",
    "skv": "skaven",
    "lzd": "lizardmen",
    "emp": "human", "brt": "human", "ksl": "human", "cth": "human", "nor": "human",
}


def preset_for(subculture):
    """'wh_main_sc_grn_greenskins' -> 'orc'; unknown -> 'human'."""
    parts = (subculture or "").split("_")
    for i, part in enumerate(parts[:-1]):
        if part == "sc" and parts[i + 1] in SUBCULTURE:
            return SUBCULTURE[parts[i + 1]]
    return "human"
GAP_S = 0.07
RADIO_FX = False             # player 2026-12-09: no squawk/hiss/band filter; plain clear voice
LEAD_S = 0.30                # silence before speech: wireless headsets clip the first ~0.2 s while waking ("Lord" -> "rd")
TRIM_PAD_S = 0.08            # keep soft word onsets/endings when trimming chunk silence
HELPER = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try { $s.SelectVoice('%VOICE%') } catch { }
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(%RATE%, [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)
[Console]::Out.WriteLine('READY ' + $s.Voice.Name); [Console]::Out.Flush()
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($line -eq $null -or $line -eq 'QUIT') { break }
  $parts = $line.Split([char]9, 3)
  try { $s.Rate = [int]$parts[1]; $s.SetOutputToWaveFile($parts[0], $fmt); $s.Speak($parts[2]); $s.SetOutputToNull(); [Console]::Out.WriteLine('OK') }
  catch { [Console]::Out.WriteLine('ERR ' + $_.Exception.Message) }
  [Console]::Out.Flush()
}
"""


def cache_dir():
    d = os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()), "TW3VC", "radio")
    os.makedirs(d, exist_ok=True)
    return d


def read_wav(path):
    with wave.open(path, "rb") as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0


def wav_bytes(x):
    pcm = (np.clip(x, -1, 1) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def trim(x, thresh=0.004):
    idx = np.nonzero(np.abs(x) > thresh)[0]
    if len(idx) == 0:
        return x[:0]
    pad = int(TRIM_PAD_S * RATE)
    return x[max(0, idx[0] - pad): idx[-1] + pad]


def radio_filter(x, rng):
    """Band-limit to 300-3000 Hz (FFT mask with soft edges), overdrive, hiss, squelch bursts, normalise."""
    n = len(x)
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1.0 / RATE)
    mask = 1 / (1 + (300 / np.maximum(f, 1)) ** 4) / (1 + (f / 3000) ** 4)
    y = np.fft.irfft(spec * mask, n)
    y = y / (np.max(np.abs(y)) + 1e-9)
    y = np.tanh(2.2 * y) / np.tanh(2.2)
    y = y + rng.normal(0, 0.025, n)

    def burst(sec, level):
        m = int(sec * RATE)
        b = rng.normal(0, level, m)
        b = np.fft.irfft(np.fft.rfft(b) * np.fft.rfftfreq(m, 1.0 / RATE).clip(500, 4000) / 4000, m)
        return b * np.linspace(1, 0.2, m)

    y = np.concatenate([burst(0.06, 0.5), y, burst(0.14, 0.45)])
    return 0.8 * y / (np.max(np.abs(y)) + 1e-9)


def hall_reverb(x, mix, size=1.0):
    """Schroeder hall: pre-delay, 4 damped parallel combs (warm, no metallic ring), 2 allpass diffusers."""
    tail = int(0.9 * size * RATE)
    y = np.concatenate([np.zeros(int(0.02 * RATE), dtype=np.float32), x, np.zeros(tail, dtype=np.float32)])
    n = len(y)
    wet = np.zeros(n, dtype=np.float64)
    yl = y.tolist()
    for ms, g in ((50.3, 0.80), (56.1, 0.79), (61.7, 0.78), (68.9, 0.77)):
        d = int(ms * size / 1000 * RATE)
        damp = 0.35
        buf = [0.0] * n
        lp = 0.0
        for i in range(n):
            fb = buf[i - d] if i >= d else 0.0
            lp = (1 - damp) * fb + damp * lp          # low-pass in the loop: highs die first, like stone
            buf[i] = yl[i] + g * lp
        wet += np.asarray(buf)
    for ms, g in ((5.0, 0.7), (1.7, 0.7)):
        d = int(ms / 1000 * RATE)
        inp = wet.tolist()
        out = [0.0] * n
        for i in range(n):
            xd = inp[i - d] if i >= d else 0.0
            od = out[i - d] if i >= d else 0.0
            out[i] = -g * inp[i] + xd + g * od
        wet = np.asarray(out)
    wet = wet / (np.max(np.abs(wet)) + 1e-9)
    dry = np.concatenate([x, np.zeros(n - len(x), dtype=np.float32)])
    return ((1 - mix) * dry + mix * wet).astype(np.float32)


def voice_fx(x, pr, rng):
    """Faction texture: resample (pitch+tempo), overdrive, ring modulation, hollow comb echo, reverb, hiss."""
    k = pr.get("k", 1.0)
    if k != 1.0 and len(x) > 1:
        n = int(len(x) / k)
        x = np.interp(np.arange(n) * k, np.arange(len(x)), x).astype(np.float32)
    x = x / (np.max(np.abs(x)) + 1e-9)
    if "sss" in pr:
        # snake hiss: boost the sibilant band (>3.5 kHz) and add noise that follows it, so the hiss rises only on
        # s/sh/z sounds instead of running constantly like static
        n = len(x)
        f = np.fft.rfftfreq(n, 1.0 / RATE)
        hi = np.fft.irfft(np.fft.rfft(x) * (f > 3500), n).astype(np.float32)
        w = int(0.02 * RATE)
        env = np.convolve(np.abs(hi), np.ones(w, dtype=np.float32) / w, mode="same")
        env = env / (np.max(env) + 1e-9)
        noise = np.fft.irfft(np.fft.rfft(rng.normal(0, 1, n)) * ((f > 4000) & (f < 9000)), n).astype(np.float32)
        noise = noise / (np.max(np.abs(noise)) + 1e-9)
        x = x + pr["sss"] * hi + 0.35 * env ** 1.5 * noise
        x = x / (np.max(np.abs(x)) + 1e-9)
    if "drive" in pr:
        g = pr["drive"]
        x = np.tanh(g * x) / np.tanh(g)
    if "ring" in pr:
        f, mix = pr["ring"]
        x = (1 - mix) * x + mix * x * np.sin(2 * np.pi * f * np.arange(len(x)) / RATE)
    if "comb" in pr:
        d, fb = int(pr["comb"][0] * RATE), pr["comb"][1]
        y = np.concatenate([x, np.zeros(d * 4, dtype=np.float32)])
        for i in range(d, len(y)):
            y[i] += fb * y[i - d]
        x = y
    if "breath" in pr:
        # cold breath: airy noise that follows the speech envelope (only while words are spoken)
        n = len(x)
        w = int(0.03 * RATE)
        env = np.convolve(np.abs(x), np.ones(w, dtype=np.float32) / w, mode="same")
        env = env / (np.max(env) + 1e-9)
        f = np.fft.rfftfreq(n, 1.0 / RATE)
        air = np.fft.irfft(np.fft.rfft(rng.normal(0, 1, n)) * ((f > 1500) & (f < 7000)), n).astype(np.float32)
        x = x + pr["breath"] * env * air / (np.max(np.abs(air)) + 1e-9)
    if "reverb" in pr:
        x = hall_reverb(x, pr["reverb"], pr.get("hall", 1.0))
    if "hiss" in pr:
        x = x + rng.normal(0, pr["hiss"], len(x)).astype(np.float32)
    return x


def tone(kind):
    """Settings "Chime / buzz": a soft two-note rising chime (accepted) or a soft low buzz (not accepted)."""
    def env(n):
        a = np.minimum(1.0, np.arange(n) / (0.01 * RATE))                  # 10 ms attack
        return (a * np.exp(-np.arange(n) / (0.09 * RATE))).astype(np.float32)
    if kind == "ok":
        n = int(0.16 * RATE)
        t = np.arange(n) / RATE
        notes = [np.sin(2 * np.pi * f * t) * env(n) for f in (880.0, 1320.0)]
        x = np.concatenate([notes[0][: int(0.09 * RATE)], notes[1]])
        return (0.22 * x).astype(np.float32)
    n = int(0.24 * RATE)
    t = np.arange(n) / RATE
    x = sum(np.sin(2 * np.pi * 150.0 * k * t) / k for k in (1, 3, 5))     # soft, rounded square wave
    a = np.minimum(1.0, np.minimum(np.arange(n), n - np.arange(n)) / (0.02 * RATE))
    return (0.16 * x * a / np.max(np.abs(x))).astype(np.float32)


class Radio:
    def __init__(self, log=print, enabled=None, preset="human"):
        self.log = log
        self.settings_path = os.path.join(os.path.dirname(cache_dir()), "settings.json")
        self.enabled = self._load_setting("radio_on", True) if enabled is None else enabled
        self.preset = preset
        self.fixed = None            # settings "Reply voice": a preset name, or None = matches your race
        self.subculture = None
        self.dir = cache_dir()
        self.rng = np.random.default_rng()
        self.q = queue.Queue()
        self._lock = threading.Lock()
        self.proc = None
        self.worker = threading.Thread(target=self._work, name="tw3vc-radio", daemon=True)

    # ---- speech helper -------------------------------------------------------------------------------------------
    def start(self):
        script = HELPER.replace("%VOICE%", VOICE).replace("%RATE%", str(RATE))
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, encoding="utf-8", creationflags=flags)
        first = self.proc.stdout.readline().strip()
        self.log("RADIO helper %s" % first)
        if not first.startswith("READY"):
            raise OSError("speech helper failed: %r" % first)
        self.worker.start()

    def stop(self):
        self.q.put(None)
        self.worker.join(3)
        if self.proc:
            try:
                self.proc.stdin.write("QUIT\n")
                self.proc.stdin.flush()
                self.proc.wait(3)
            except Exception:  # noqa: BLE001
                self.proc.kill()

    def set_voice(self, choice):
        """Settings "Reply voice": "race" or one of PRESETS."""
        fixed = choice if choice in PRESETS else None
        if fixed != self.fixed:
            self.fixed = fixed
            self.set_subculture(self.subculture)

    def set_subculture(self, subculture):
        self.subculture = subculture
        p = self.fixed or preset_for(subculture)
        if p != self.preset:
            self.preset = p
            self.log("RADIO preset=%s subculture=%s" % (p, subculture))

    def chunk_path(self, text, rate):
        h = hashlib.sha1(("%s|%d|%d|%s" % (VOICE, rate, RATE, text)).encode("utf-8")).hexdigest()[:16]
        return os.path.join(self.dir, h + ".wav")

    def render(self, text, rate=None):
        """Make sure a chunk is cached; returns (path, rendered_now)."""
        rate = PRESETS[self.preset]["rate"] if rate is None else rate
        path = self.chunk_path(text, rate)
        if os.path.exists(path):
            return path, False
        with self._lock:
            tmp = path + ".tmp.wav"
            self.proc.stdin.write("%s\t%d\t%s\n" % (tmp, rate, text.replace("\t", " ").replace("\n", " ")))
            self.proc.stdin.flush()
            ans = self.proc.stdout.readline().strip()
            if ans != "OK":
                raise OSError("speech failed for %r: %s" % (text, ans))
            os.replace(tmp, path)
        return path, True

    # ---- replies ---------------------------------------------------------------------------------------------------
    def compose(self, chunks, preset=None):
        pr = PRESETS[preset or self.preset]
        parts = []
        gap = np.zeros(int(GAP_S * RATE), dtype=np.float32)
        for c in chunks:
            parts += [trim(read_wav(self.render(c, pr["rate"])[0])), gap]
        x = voice_fx(np.concatenate(parts[:-1]), pr, self.rng)
        loud = np.nonzero(np.abs(x) > 0.003 * np.max(np.abs(x)))[0]      # drop the silent end of a reverb tail
        if len(loud):
            x = x[: loud[-1] + int(0.05 * RATE)]
        x = radio_filter(x, self.rng) if RADIO_FX else 0.8 * x / (np.max(np.abs(x)) + 1e-9)
        return np.concatenate([np.zeros(int(LEAD_S * RATE), dtype=np.float32), x])

    def _load_setting(self, key, default):
        try:
            with open(self.settings_path, encoding="utf-8") as f:
                return json.load(f).get(key, default)
        except (OSError, ValueError):
            return default

    def set_enabled(self, on):
        """Voice "radio on/off" (player 2026-12-09). Remembered in settings.json between sessions."""
        self.enabled = bool(on)
        try:
            try:
                with open(self.settings_path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                data = {}
            data["radio_on"] = self.enabled
            tmp = self.settings_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.settings_path)
        except OSError as e:
            self.log("RADIO settings write failed %r" % (e,))
        self.log("RADIO enabled=%s" % self.enabled)

    def say(self, chunks, force=False):
        """Queue a reply (list of chunk strings). Older queued replies are dropped.
        force: speak even when the radio is off (used once, to confirm "radio off")."""
        if (not self.enabled and not force) or not chunks:
            return
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        self.q.put((list(chunks), time.perf_counter()))

    def beep(self, kind):
        """Queue a chime ("ok") or buzz ("bad") (settings "Chime / buzz"). Older queued sounds are dropped."""
        while True:
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        self.q.put(("tone", kind))

    def prewarm(self, texts):
        """Render chunks in the background (roster callsigns, fixed phrases)."""
        threading.Thread(target=self._prewarm, args=(list(texts),), name="tw3vc-radio-prewarm", daemon=True).start()

    def _prewarm(self, texts):
        try:
            t0, new = time.perf_counter(), 0
            for t in texts:
                new += self.render(t)[1]
            self.log("RADIO prewarm chunks=%d new=%d ms=%d" % (len(texts), new, (time.perf_counter() - t0) * 1000))
        except Exception as e:  # noqa: BLE001
            self.log("RADIO prewarm error %r" % (e,))

    def _work(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            try:
                if item[0] == "tone":
                    winsound.PlaySound(wav_bytes(tone(item[1])), winsound.SND_MEMORY)
                    self.log("RADIO tone=%s" % item[1])
                    continue
                chunks, t_req = item
                data = wav_bytes(self.compose(chunks))
                ms = int((time.perf_counter() - t_req) * 1000)
                winsound.PlaySound(data, winsound.SND_MEMORY)     # blocks this worker until played
                self.log("RADIO say=[%s] ready_ms=%d" % (" | ".join(chunks), ms))
            except Exception as e:  # noqa: BLE001
                self.log("RADIO error %r" % (e,))
