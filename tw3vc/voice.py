"""Mic capture + Vosk recognition with a constrained grammar (P1.2).

Audio runs continuously into a short ring buffer (pre-roll, so the first syllable is not lost when the key goes down a
moment late). While push-to-talk is held, blocks are fed to the recogniser; on release the final result is returned
through on_result(text, info). Recognition happens on a worker thread, never on the audio or hook thread.
"""
import collections
import json
import queue
import threading
import time

import sounddevice as sd
import vosk

PREROLL_S = 0.3
BLOCK_S = 0.05


class Voice:
    def __init__(self, model_path, on_result, device=None, log=print):
        vosk.SetLogLevel(-1)
        self.model = vosk.Model(model_path)
        self.on_result, self.log = on_result, log
        info = sd.query_devices(device, kind="input")
        self.rate = int(info["default_samplerate"])
        self.device_name = info["name"]
        self.block = int(self.rate * BLOCK_S)
        self.preroll = collections.deque(maxlen=max(1, int(PREROLL_S / BLOCK_S)))
        self.q = queue.Queue()
        self.talking = False
        self.grammar_json = None
        self._lock = threading.Lock()
        self.stream = sd.RawInputStream(samplerate=self.rate, blocksize=self.block, device=device, channels=1,
                                        dtype="int16", callback=self._audio)
        self.worker = threading.Thread(target=self._work, name="tw3vc-voice", daemon=True)

    def set_phrases(self, phrases):
        with self._lock:
            self.grammar_json = json.dumps(list(phrases) + ["[unk]"])

    def start(self):
        self.worker.start()
        self.stream.start()
        self.log("VOICE mic=%s rate=%d" % (self.device_name, self.rate))

    def stop(self):
        self.stream.stop()
        self.stream.close()
        self.q.put(("quit", None))
        self.worker.join(2)

    # called from the PTT hook thread: just queue an event
    def press(self):
        self.q.put(("press", time.perf_counter()))

    def release(self):
        self.q.put(("release", time.perf_counter()))

    def _audio(self, data, frames, t, status):
        self.q.put(("audio", bytes(data)))

    def _work(self):
        rec, t_press = None, None
        while True:
            kind, val = self.q.get()
            if kind == "quit":
                return
            if kind == "audio":
                if rec is not None:
                    rec.AcceptWaveform(val)
                else:
                    self.preroll.append(val)
            elif kind == "press" and rec is None:
                with self._lock:
                    g = self.grammar_json
                rec = vosk.KaldiRecognizer(self.model, self.rate, g) if g else vosk.KaldiRecognizer(self.model, self.rate)
                for blk in self.preroll:
                    rec.AcceptWaveform(blk)
                self.preroll.clear()
                t_press = val
            elif kind == "release" and rec is not None:
                # drain audio already captured up to the release moment
                time.sleep(0.15)
                while True:
                    try:
                        k2, v2 = self.q.get_nowait()
                    except queue.Empty:
                        break
                    if k2 == "audio":
                        rec.AcceptWaveform(v2)
                    else:
                        self.q.put((k2, v2))
                        break
                res = json.loads(rec.FinalResult())
                done = time.perf_counter()
                rec = None
                info = dict(held_s=val - t_press, latency_ms=int((done - val) * 1000))
                try:
                    self.on_result(res.get("text", ""), info)
                except Exception as e:  # noqa: BLE001
                    self.log("VOICE on_result error %r" % (e,))
