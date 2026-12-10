"""One spoken conversation: listen -> transcribe -> ask Aria -> speak. All decisions live here and are
testable with fake hardware.

SAFETY: voice can never APPROVE anything. A spoken 'yes' could come from a video, a TV or a passer-by, so
approvals always go to the on-screen prompt (or Telegram). VoiceChannel.confirm enforces that in code."""
import re
import threading

import settings
from channels.base import Channel
from voice.audio import MicError
from voice.tts import shorten_for_speech

STOP_PHRASES = ("stop listening", "that's all", "thats all", "goodbye aria", "stop voice", "end conversation")


def is_stop(text):
    t = re.sub(r"[^a-z' ]", "", text.lower()).strip()
    return any(p in t for p in STOP_PHRASES)


class VoiceChannel(Channel):
    name = "voice"

    def __init__(self, approver=None):
        self.approver = approver          # the on-screen channel that shows approval dialogs

    async def say(self, text):
        if self.approver:                 # status messages (e.g. 'camera on') appear on screen
            await self.approver.say(text)

    async def confirm(self, text):
        if self.approver is None:
            return False                  # no screen to approve on: the action is declined
        await self.say("I need your approval on screen for that.")
        return await self.approver.confirm(text)


class VoiceSession:
    def __init__(self, ask, recorder, stt, tts, status=None):
        self.ask, self.recorder, self.stt, self.tts = ask, recorder, stt, tts
        self.status = status or (lambda state, detail="": None)
        self.interrupted = False

    def one_turn(self):
        """Returns 'ok', 'silence', 'stop' or 'error'."""
        self.status("listening")
        try:
            audio = self.recorder.record()
        except MicError as e:
            self.status("error", f"Microphone problem: {e}")
            return "error"
        if audio is None:
            self.status("idle")
            return "silence"
        self.status("thinking", "transcribing")
        try:
            text = self.stt.transcribe(audio)
        except Exception as e:
            self.status("error", f"Speech recognition failed: {e}")
            return "error"
        if not text.strip():
            self.status("idle")
            return "silence"
        if is_stop(text):
            self.speak("Okay.")
            self.status("idle")
            return "stop"
        self.status("thinking", text)
        try:
            reply = self.ask(text)
        except Exception as e:
            reply = f"Sorry, something went wrong: {e}"
        self.speak(reply)
        self.status("idle")
        return "ok"

    def speak(self, reply):
        spoken = shorten_for_speech(reply, settings.get("reply.max_voice_sentences"))
        self.status("speaking", spoken)
        self.interrupted = False
        done, monitor = threading.Event(), None
        if settings.get("voice.barge_in"):
            monitor = threading.Thread(target=self._watch_for_interruption, args=(done,), daemon=True)
            try:
                self.recorder.start_monitor()
                monitor.start()
            except MicError as e:
                self.status("error", f"Can't listen for interruptions: {e}")
                monitor = None
        try:
            self.tts.speak(spoken, settings.get("voice.speed"))
        finally:
            done.set()
            if monitor:
                monitor.join(timeout=2)
                self.recorder.stop_monitor()

    def _watch_for_interruption(self, done):
        loud = 0
        while not done.is_set():
            loud = loud + 1 if self.recorder.speech_started() else 0
            if loud >= 2:                      # ~0.2 s of you talking over Aria
                self.interrupted = True
                self.tts.stop()
                return

    def run_continuous(self, max_silent_turns=2):
        silent = 0
        while True:
            result = self.one_turn()
            if result in ("stop", "error"):
                return result
            silent = silent + 1 if result == "silence" else 0
            if silent >= max_silent_turns:
                self.status("idle", "(ended: I heard nothing)")
                return "silence"
