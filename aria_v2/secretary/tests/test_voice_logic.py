"""Voice logic with fake hardware. These prove the decisions (when you've finished speaking, how replies are
shortened, interruptions, errors, and that voice can never approve an action). The real microphone, Whisper
and Piper need your laptop: run `python main.py --voice-test`."""
from . import _env  # noqa: F401
import asyncio
import os
import sys
import tempfile
import threading
import time
import types
import unittest
import wave
from unittest import mock

import settings
from voice import tts as ttsmod
from voice.audio import Endpointer, MicError, resolve_device
from voice.session import VoiceChannel, VoiceSession, is_stop
from voice.stt import Transcriber
from .helpers import clean_db


def feed_all(ep, readings):
    return [ep.feed(r) for r in readings]


class TestEndpointer(unittest.TestCase):
    def test_detects_a_spoken_sentence(self):
        ep = Endpointer()
        states = feed_all(ep, [100] * 3 + [100] * 5 + [2000] * 10 + [120] * 15)
        self.assertEqual(states[-1], "done")
        self.assertIn("speaking", states)
        self.assertEqual(states.index("done"), 3 + 5 + 10 + 11)          # 1.2 s of quiet after speech ends it

    def test_nobody_speaks_times_out(self):
        self.assertEqual(feed_all(Endpointer(start_timeout=2.0), [100] * 30)[-1], "timeout")

    def test_pauses_shorter_than_the_limit_dont_cut_you_off(self):
        ep = Endpointer()
        states = feed_all(ep, [100] * 3 + [2000] * 5 + [100] * 8 + [2000] * 5 + [100] * 15)   # 0.8 s pause mid-sentence
        self.assertEqual(states.index("done"), 3 + 5 + 8 + 5 + 11)

    def test_noisy_room_raises_the_threshold(self):
        noisy = Endpointer()
        feed_all(noisy, [800, 900, 850])
        self.assertEqual(noisy.threshold, 2000.0)                            # quietest reading (800) x 2.5
        quiet = Endpointer()
        feed_all(quiet, [50, 60, 55])
        self.assertEqual(quiet.threshold, 300)                             # never below the minimum
        self.assertEqual(feed_all(noisy, [1500] * 70)[-1], "timeout")      # background hum alone is not speech

    def test_speaking_right_away_doesnt_ruin_calibration(self):
        ep = Endpointer()
        states = feed_all(ep, [2500, 100, 2500] + [2500] * 5 + [100] * 15)   # quietest of first 3 readings is used
        self.assertEqual(states[-1], "done")

    def test_max_length_cuts_off_endless_talking(self):
        self.assertEqual(feed_all(Endpointer(max_sec=3.0), [100] * 3 + [2000] * 100)[-1], "done")

    def test_device_setting(self):
        self.assertIsNone(resolve_device(""))
        self.assertEqual(resolve_device("2"), 2)
        self.assertEqual(resolve_device("Headset"), "Headset")


class TestSpeechShaping(unittest.TestCase):
    def test_shorten(self):
        long = "First point. Second point. Third point. Fourth point."
        self.assertEqual(ttsmod.shorten_for_speech(long, 2), "First point. Second point. I've put the rest on screen.")
        self.assertEqual(ttsmod.shorten_for_speech("Short one.", 3), "Short one.")
        spoken = ttsmod.shorten_for_speech("Try this:\n```python\nprint('hi')\n```\nSee https://example.com/docs for **more** info.", 5)
        for gone in ("print(", "https://", "**", "```"):
            self.assertNotIn(gone, spoken)
        self.assertIn("code is on screen", spoken)
        self.assertEqual(ttsmod.shorten_for_speech("- apples\n- pears\n1. plums", 5), "apples pears plums")

    def test_sentence_splitting(self):
        self.assertEqual(ttsmod.split_sentences("Hi there. How are you? Fine!"), ["Hi there.", "How are you?", "Fine!"])
        self.assertEqual(ttsmod.split_sentences("   "), [])

    def test_stop_phrases(self):
        for t in ("Stop listening", "ok that's all", "Goodbye, Aria!", "thats all thanks"):
            self.assertTrue(is_stop(t), t)
        for t in ("don't stop the music", "what's the time"):
            self.assertFalse(is_stop(t), t)


class FakeRecorder:
    def __init__(self, results, loud_after=None):
        self.results, self.records, self.monitor_started, self.monitor_stopped = list(results), 0, 0, 0
        self.polls, self.loud_after = 0, loud_after

    def record(self):
        self.records += 1
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def start_monitor(self):
        self.monitor_started += 1

    def stop_monitor(self):
        self.monitor_stopped += 1

    def speech_started(self):
        self.polls += 1
        time.sleep(0.01)
        return self.loud_after is not None and self.polls > self.loud_after


class FakeSTT:
    def __init__(self, *texts):
        self.texts = list(texts)

    def transcribe(self, audio):
        t = self.texts.pop(0)
        if isinstance(t, Exception):
            raise t
        return t


class FakeTTS:
    def __init__(self, blocking=False):
        self.spoken, self.stopped, self.blocking, self.speeds = [], threading.Event(), blocking, []

    def speak(self, text, speed=1.0):
        self.spoken.append(text)
        self.speeds.append(speed)
        if self.blocking:
            self.stopped.wait(3)

    def stop(self):
        self.stopped.set()


AUDIO = object()


class TestVoiceSession(unittest.TestCase):
    def setUp(self):
        clean_db()
        self.states = []

    def make(self, recorder, stt, tts=None, ask=None):
        self.asked = []
        ask = ask or (lambda text: (self.asked.append(text) or "Sure thing. Done."))
        return VoiceSession(ask, recorder, stt, tts or FakeTTS(), lambda s, d="": self.states.append((s, d)))

    def test_normal_turn(self):
        settings.set_value("voice.speed", "1.3")
        s = self.make(FakeRecorder([AUDIO]), FakeSTT("remind me to stretch"))
        self.assertEqual(s.one_turn(), "ok")
        self.assertEqual(self.asked, ["remind me to stretch"])
        self.assertEqual((s.tts.spoken, s.tts.speeds), (["Sure thing. Done."], [1.3]))
        self.assertEqual([x[0] for x in self.states], ["listening", "thinking", "thinking", "speaking", "idle"])

    def test_long_replies_are_shortened_when_spoken(self):
        settings.set_value("reply.max_voice_sentences", "1")
        s = self.make(FakeRecorder([AUDIO]), FakeSTT("tell me things"), ask=lambda t: "One. Two. Three.")
        s.one_turn()
        self.assertEqual(s.tts.spoken, ["One. I've put the rest on screen."])

    def test_silence_stop_and_failures(self):
        self.assertEqual(self.make(FakeRecorder([None]), FakeSTT()).one_turn(), "silence")
        self.assertEqual(self.make(FakeRecorder([AUDIO]), FakeSTT("   ")).one_turn(), "silence")
        s = self.make(FakeRecorder([AUDIO]), FakeSTT("okay stop listening"))
        self.assertEqual(s.one_turn(), "stop")
        self.assertEqual(self.asked, [])                                       # the stop phrase isn't sent to the AI
        s = self.make(FakeRecorder([MicError("no device")]), FakeSTT())
        self.assertEqual(s.one_turn(), "error")
        self.assertIn("Microphone problem: no device", self.states[-1][1])
        self.assertEqual(self.asked, [])
        s = self.make(FakeRecorder([AUDIO]), FakeSTT(RuntimeError("model missing")))
        self.assertEqual(s.one_turn(), "error")
        self.assertIn("Speech recognition failed", self.states[-1][1])

    def test_ai_failure_is_spoken_not_a_crash(self):
        def boom(text):
            raise RuntimeError("providers down")
        s = self.make(FakeRecorder([AUDIO]), FakeSTT("hello"), ask=boom)
        self.assertEqual(s.one_turn(), "ok")
        self.assertIn("something went wrong", s.tts.spoken[0])

    def test_continuous_conversation(self):
        s = self.make(FakeRecorder([AUDIO, AUDIO, AUDIO]), FakeSTT("hi", "and another thing", "that's all"))
        self.assertEqual(s.run_continuous(), "stop")
        self.assertEqual(self.asked, ["hi", "and another thing"])
        s = self.make(FakeRecorder([None, None, AUDIO]), FakeSTT("never reached"))
        self.assertEqual(s.run_continuous(max_silent_turns=2), "silence")      # gives up quietly after two empty turns
        s = self.make(FakeRecorder([AUDIO, None, AUDIO, None, None]), FakeSTT("a", "b"))
        self.assertEqual(s.run_continuous(max_silent_turns=2), "silence")      # silence counter resets after speech

    def test_barge_in_off_by_default_never_touches_the_mic_while_speaking(self):
        rec = FakeRecorder([AUDIO])
        s = self.make(rec, FakeSTT("hi"))
        s.one_turn()
        self.assertEqual((rec.monitor_started, rec.polls), (0, 0))

    def test_barge_in_interrupts_speech(self):
        settings.set_value("voice.barge_in", "on")
        rec = FakeRecorder([AUDIO], loud_after=3)
        tts = FakeTTS(blocking=True)                                         # would talk for 3 s if not interrupted
        s = self.make(rec, FakeSTT("hi"), tts)
        start = time.time()
        s.one_turn()
        self.assertLess(time.time() - start, 2)
        self.assertTrue(s.interrupted and tts.stopped.is_set())
        self.assertEqual((rec.monitor_started, rec.monitor_stopped), (1, 1))   # monitor mic always closed again

    def test_barge_in_mic_failure_doesnt_break_speaking(self):
        settings.set_value("voice.barge_in", "on")
        rec = FakeRecorder([AUDIO])
        rec.start_monitor = lambda: (_ for _ in ()).throw(MicError("busy"))
        s = self.make(rec, FakeSTT("hi"))
        self.assertEqual(s.one_turn(), "ok")
        self.assertTrue(any("interruptions" in d for _, d in self.states))


class TestVoiceNeverApproves(unittest.TestCase):
    def test_no_screen_means_declined_and_no_listening(self):
        rec = FakeRecorder([])
        ch = VoiceChannel(approver=None)
        self.assertFalse(asyncio.run(ch.confirm("Delete everything?")))
        self.assertEqual(rec.records, 0)

    def test_approvals_go_to_the_screen(self):
        log = []

        class Screen:
            async def say(self, t):
                log.append(("say", t))

            async def confirm(self, t):
                log.append(("confirm", t))
                return True
        ch = VoiceChannel(Screen())
        self.assertTrue(asyncio.run(ch.confirm("Send email to bob?")))
        self.assertEqual([k for k, _ in log], ["say", "confirm"])
        self.assertIn("on screen", log[0][1])

    def test_spoken_yes_cannot_approve(self):
        # Even if the microphone hears "yes, approve", VoiceChannel has no code path that listens.
        import inspect
        src = inspect.getsource(VoiceChannel)
        self.assertNotIn("record", src)
        self.assertNotIn("transcribe", src)


class TestSpeaker(unittest.TestCase):
    def make_wav(self, seconds=0.2):
        path = os.path.join(tempfile.mkdtemp(), "t.wav")
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(b"\x00\x00" * int(8000 * seconds))
        return path

    def test_piper_failure_falls_back_to_windows_voice_once(self):
        sp = ttsmod.Speaker()
        said, attempts = [], []

        def failing_piper(sentence, speed, path):
            attempts.append(sentence)
            raise RuntimeError("piper not installed")
        sp._piper_synth = failing_piper
        sp._sapi_speak = lambda sentence, speed: said.append(sentence)
        sp.speak("One. Two. Three.")
        self.assertEqual(said, ["One.", "Two.", "Three."])
        self.assertEqual(attempts, ["One."])                                # didn't keep retrying piper for every sentence
        self.assertEqual(sp._backend, "sapi")

    def test_piper_path_plays_wav_and_stop_cuts_it_off(self):
        wav = self.make_wav(2.0)
        calls = []
        fake_winsound = types.SimpleNamespace(SND_FILENAME=1, SND_ASYNC=2, PlaySound=lambda *a: calls.append(a))
        sp = ttsmod.Speaker()
        with mock.patch.dict(sys.modules, {"winsound": fake_winsound}):
            threading.Timer(0.2, sp.stop).start()
            start = time.time()
            sp._play_wav(wav)
        self.assertLess(time.time() - start, 1.5)                            # stopped well before the 2 s clip ended
        self.assertEqual(calls[-1][0], None)                                 # told Windows to stop the sound

    def test_stop_prevents_remaining_sentences(self):
        sp = ttsmod.Speaker()
        said = []

        def slow_sapi(sentence, speed):
            said.append(sentence)
            sp.stop()
        sp._backend = "sapi"
        sp._sapi_speak = slow_sapi
        sp.speak("A. B. C.")
        self.assertEqual(said, ["A."])


class TestTranscriber(unittest.TestCase):
    def test_lazy_load_and_unload_when_idle(self):
        t = Transcriber()
        fake_model = types.SimpleNamespace(transcribe=lambda audio, **kw: ([types.SimpleNamespace(text=" hello "),
                                                                          types.SimpleNamespace(text="world ")], None))
        fw = types.ModuleType("faster_whisper")
        fw.WhisperModel = lambda name, **kw: fake_model
        with mock.patch.dict(sys.modules, {"faster_whisper": fw}):
            self.assertIsNone(t.model)
            self.assertEqual(t.transcribe(object()), "hello world")
            self.assertIsNotNone(t.model)
            self.assertFalse(t.unload_if_idle(300))                          # just used: keep it
            t.last_used -= 1000
            self.assertTrue(t.unload_if_idle(300))                           # idle: gives the RAM back
            self.assertIsNone(t.model)

    def test_missing_package_gives_a_helpful_error(self):
        t = Transcriber()
        with mock.patch.dict(sys.modules, {"faster_whisper": None}):
            with self.assertRaisesRegex(RuntimeError, "pip install faster-whisper"):
                t.transcribe(object())


if __name__ == "__main__":
    unittest.main()
