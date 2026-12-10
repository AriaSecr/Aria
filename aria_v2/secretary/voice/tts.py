"""Text to speech. Piper (free, local, natural-sounding) if installed, else Windows' built-in voices (pyttsx3).
Speech is played sentence by sentence so Aria can be interrupted quickly."""
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave

import config as cfg
import settings


def split_sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def shorten_for_speech(text, max_sentences=3):
    """Make a written reply suitable for speaking: no code, links or markdown, and short."""
    t = re.sub(r"```.*?```", " (the code is on screen) ", text, flags=re.S)
    t = re.sub(r"`([^`]*)`", r"\1", t)
    t = re.sub(r"https?://\S+", "(link on screen)", t)
    t = re.sub(r"^\s*([-•*]|\d+\.)\s+", "", t, flags=re.M)
    t = re.sub(r"[*_#>]+", "", t)
    t = " ".join(t.split())
    sentences = split_sentences(t)
    if len(sentences) > max_sentences:
        return " ".join(sentences[:max_sentences]) + " I've put the rest on screen."
    return t


class Speaker:
    def __init__(self):
        self._stop = threading.Event()
        self._backend = None          # 'piper' | 'sapi' | None (not decided yet)
        self.voices_dir = cfg.DATA / "voices"

    # ---- backends (small, replaceable in tests) ----
    def _piper_synth(self, sentence, speed, wav_path):
        voice = settings.get("voice.speaker_voice") or "en_GB-alan-medium"
        cmd = [sys.executable, "-m", "piper", "-m", voice, "-f", wav_path, "--data-dir", str(self.voices_dir),
               "--length-scale", str(round(1.0 / max(0.5, min(2.0, speed)), 2))]
        r = subprocess.run(cmd, input=sentence, capture_output=True, text=True, timeout=60)
        if r.returncode != 0 or not os.path.exists(wav_path):
            raise RuntimeError((r.stderr or "piper failed").strip()[-300:])

    def _play_wav(self, path):
        import winsound
        with wave.open(path) as w:
            seconds = w.getnframes() / float(w.getframerate())
        winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        end = time.time() + seconds
        while time.time() < end and not self._stop.is_set():
            time.sleep(0.05)
        if self._stop.is_set():
            winsound.PlaySound(None, winsound.SND_ASYNC)     # cut the sound off immediately

    def _sapi_speak(self, sentence, speed):
        import pyttsx3
        engine = pyttsx3.init()
        engine.setProperty("rate", int(180 * speed))
        want = settings.get("voice.speaker_voice").lower()
        if want:
            for v in engine.getProperty("voices"):
                if want in v.name.lower():
                    engine.setVoice(v.id) if hasattr(engine, "setVoice") else engine.setProperty("voice", v.id)
                    break
        engine.say(sentence)
        engine.runAndWait()

    # ---- public ----
    def speak(self, text, speed=1.0):
        self._stop.clear()
        for sentence in split_sentences(text):
            if self._stop.is_set():
                break
            if self._backend in (None, "piper"):
                path = os.path.join(tempfile.gettempdir(), f"aria_tts_{os.getpid()}.wav")
                try:
                    self._piper_synth(sentence, speed, path)
                    self._backend = "piper"
                    self._play_wav(path)
                    continue
                except Exception as e:
                    if self._backend is None:
                        print(f"[voice] Piper not available ({e}); using Windows voices instead.")
                    self._backend = "sapi"
                finally:
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            self._sapi_speak(sentence, speed)

    def stop(self):
        self._stop.set()
