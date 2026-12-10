"""Microphone handling. The 'decide when you stopped talking' logic (Endpointer) is separate from the
hardware (Recorder) so it can be tested without a microphone."""
import threading

import settings

SAMPLE_RATE = 16000
BLOCK = 1600          # 0.1 s of audio per read


class MicError(Exception):
    """Anything wrong with the microphone, in words a person can act on."""


class Endpointer:
    """Watches loudness readings (RMS, one per 0.1 s) and says when you've started and finished speaking.
    The first few readings measure the room's background noise (we take the QUIETEST, so starting to speak
    immediately doesn't ruin it); speech is anything clearly louder than that."""

    def __init__(self, block_sec=0.1, silence_sec=1.2, max_sec=15.0, start_timeout=6.0, min_rms=300.0,
                 noise_mult=2.5, calibration_blocks=3):
        self.block, self.silence_sec, self.max_sec, self.start_timeout = block_sec, silence_sec, max_sec, start_timeout
        self.min_rms, self.noise_mult, self.calib = min_rms, noise_mult, calibration_blocks
        self.t, self.quiet, self.started, self.noise, self.threshold = 0.0, 0.0, False, [], min_rms

    def feed(self, rms):
        """Returns 'waiting' | 'speaking' | 'done' (finished a sentence) | 'timeout' (nobody spoke)."""
        self.t += self.block
        if len(self.noise) < self.calib:
            self.noise.append(rms)
            if len(self.noise) == self.calib:
                self.threshold = max(self.min_rms, min(self.noise) * self.noise_mult)
            return "waiting"
        if rms >= self.threshold:
            self.started, self.quiet = True, 0.0
        elif self.started:
            self.quiet += self.block
        if self.started and self.quiet >= self.silence_sec:
            return "done"
        if self.t >= self.max_sec:
            return "done" if self.started else "timeout"
        if not self.started and self.t >= self.start_timeout:
            return "timeout"
        return "speaking" if self.started else "waiting"


def resolve_device(value):
    v = str(value).strip()
    if not v:
        return None
    return int(v) if v.isdigit() else v


def list_input_devices():
    try:
        import sounddevice as sd
    except ImportError:
        raise MicError("The 'sounddevice' package is not installed (pip install sounddevice numpy).")
    return [(i, d["name"]) for i, d in enumerate(sd.query_devices()) if d.get("max_input_channels", 0) > 0]


class Recorder:
    """Opens the microphone only while recording a sentence, then closes it (so Windows' mic indicator is on
    only when Aria is really listening)."""

    def __init__(self, device=None):
        self.device = device
        self._monitor, self._monitor_lock = None, threading.Lock()

    def _stream(self, blocksize=BLOCK):
        try:
            import sounddevice as sd
            return sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", device=self.device, blocksize=blocksize)
        except ImportError:
            raise MicError("The 'sounddevice' package is not installed (pip install sounddevice numpy).")
        except Exception as e:
            raise MicError(f"couldn't open the microphone ({e}). Check Windows privacy settings and the "
                           "voice.mic_device setting (python main.py --voice-test lists devices).")

    def record(self, **ep_kwargs):
        import numpy as np
        ep, chunks = Endpointer(**ep_kwargs), []
        with self._stream() as stream:
            while True:
                data, _ = stream.read(BLOCK)
                x = data[:, 0]
                chunks.append(x.copy())
                state = ep.feed(float(np.sqrt(np.mean(x.astype(np.float32) ** 2))))
                if state == "done":
                    return np.concatenate(chunks).astype(np.float32) / 32768.0
                if state == "timeout":
                    return None

    # --- barge-in support: a quiet little monitor stream while Aria is speaking ---
    def start_monitor(self):
        with self._monitor_lock:
            if self._monitor is None:
                self._monitor = self._stream()
                self._monitor.start()

    def speech_started(self, threshold=1500.0):
        import numpy as np
        with self._monitor_lock:
            if self._monitor is None:
                return False
            data, _ = self._monitor.read(BLOCK)
        return float(np.sqrt(np.mean(data.astype(np.float32) ** 2))) >= threshold

    def stop_monitor(self):
        with self._monitor_lock:
            if self._monitor is not None:
                self._monitor.stop()
                self._monitor.close()
                self._monitor = None
