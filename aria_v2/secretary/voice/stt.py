"""Speech to text with faster-whisper (free, local, CPU). The model is loaded when first needed and unloaded
after a few idle minutes, to give your RAM back."""
import threading
import time

import settings


class Transcriber:
    def __init__(self):
        self.model, self.name, self.last_used, self._lock = None, None, 0.0, threading.Lock()

    def _load(self):
        name = settings.get("voice.stt_model")
        if self.model is None or self.name != name:
            try:
                from faster_whisper import WhisperModel
            except ImportError:
                raise RuntimeError("faster-whisper is not installed (pip install faster-whisper).")
            self.model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=4)
            self.name = name

    def transcribe(self, audio):
        with self._lock:
            self._load()
            self.last_used = time.time()
            lang = "en" if str(self.name).endswith(".en") else None
            segments, _ = self.model.transcribe(audio, language=lang, vad_filter=True, beam_size=1)
            return " ".join(s.text.strip() for s in segments).strip()

    def unload_if_idle(self, seconds):
        with self._lock:
            if self.model is not None and time.time() - self.last_used > seconds:
                self.model = None
                return True
        return False
