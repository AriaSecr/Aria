"""Runs voice in the background: waits for the hotkey/button (or the wake word), then runs a conversation.
Everything is off until you turn on the setting voice.enabled."""
import asyncio
import queue
import threading

import config as cfg
import settings
from voice.audio import MicError, Recorder, resolve_device
from voice.session import VoiceChannel, VoiceSession
from voice.stt import Transcriber
from voice.tts import Speaker


class VoiceRunner(threading.Thread):
    def __init__(self, loop, handle, approver, status=None):
        super().__init__(daemon=True, name="voice")
        self.loop, self.handle, self.status = loop, handle, status or (lambda s, d="": None)
        self.channel = VoiceChannel(approver)
        self.stt, self.tts = Transcriber(), Speaker()
        self._cmds, self._stop = queue.Queue(), threading.Event()

    def trigger(self):
        """Hotkey / mic button: start listening now."""
        if settings.get("voice.enabled"):
            self._cmds.put("go")
        else:
            self.status("error", "Voice is off. Turn it on in Settings (voice.enabled).")

    def stop(self):
        self._stop.set()

    def _ask(self, text):
        return asyncio.run_coroutine_threadsafe(self.handle(text, self.channel), self.loop).result()

    def _session(self):
        rec = Recorder(resolve_device(settings.get("voice.mic_device")))
        return VoiceSession(self._ask, rec, self.stt, self.tts, self.status)

    def run(self):
        while not self._stop.is_set():
            if not settings.get("voice.enabled"):
                self._stop.wait(1.0)
                continue
            try:
                if settings.get("voice.mode") == "wake_word":
                    self._wait_for_wake_word()
                    if self._stop.is_set():
                        break
                else:
                    try:
                        self._cmds.get(timeout=0.5)
                    except queue.Empty:
                        continue
                session = self._session()
                if settings.get("voice.mode") == "push_to_talk":
                    session.one_turn()
                else:
                    session.run_continuous()
            except Exception as e:
                self.status("error", str(e))
                self._stop.wait(3)

    def _wait_for_wake_word(self):
        try:
            from openwakeword.model import Model
            import sounddevice as sd
        except ImportError:
            raise MicError("wake word needs: pip install openwakeword sounddevice")
        model = Model(wakeword_models=[cfg.WAKE_WORD], inference_framework="onnx")
        self.status("wake", f"say '{cfg.WAKE_WORD.replace('_', ' ')}' (or press the voice hotkey)")
        with sd.InputStream(samplerate=16000, channels=1, dtype="int16", blocksize=1280,
                            device=resolve_device(settings.get("voice.mic_device"))) as stream:
            while not self._stop.is_set() and settings.get("voice.enabled") and settings.get("voice.mode") == "wake_word":
                if not self._cmds.empty():
                    self._cmds.get()
                    return
                data, _ = stream.read(1280)
                if max(model.predict(data.flatten()).values(), default=0) > cfg.WAKE_THRESHOLD:
                    return
