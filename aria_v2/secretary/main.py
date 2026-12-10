"""Aria launcher.

    python main.py                    start Aria (window + tray + hotkeys + reminders + Telegram, as configured)
    python main.py --cli              text-only chat in this terminal (and /commands that work without the AI)
    python main.py --check-providers  test every AI provider / model name in providers.json
    python main.py --voice-test       check microphone, speech recognition and speech output step by step
    python main.py --benchmark        measure how fast the local AI model runs on this laptop
    python main.py --briefing         print today's briefing
    python main.py --backup-db        make a backup copy of your database now
    python main.py --auth-google      one-time Google Calendar login
    python main.py --install-autostart / --remove-autostart   start Aria when you log in to Windows
"""
import asyncio
import sys

import config as cfg

VERSION = "2.0"


def _have_provider():
    import providers
    return bool(providers.load(quiet=True).providers)


def _check_env():
    if not _have_provider():
        print("[setup needed] No AI provider is configured. Copy providers.example.json to providers.json, put at least one\n"
              "free API key in .env (GEMINI_API_KEY, GROQ_API_KEY, ...) or run Ollama locally, then run:\n"
              "    python main.py --check-providers")
        sys.exit(1)


def voice_test():
    import settings
    from voice import audio, stt, tts
    print("VOICE SELF-TEST (opens your microphone briefly)\n")
    try:
        devices = audio.list_input_devices()
    except audio.MicError as e:
        print("FAILED:", e)
        return
    print("Microphones found:")
    for i, name in devices:
        print(f"  [{i}] {name}")
    print("\nSet one with:  python main.py --cli   then   /set voice.mic_device <number>\n")
    rec = audio.Recorder(audio.resolve_device(settings.get("voice.mic_device")))
    print("1) Say a short sentence now...")
    try:
        clip = rec.record()
    except audio.MicError as e:
        print("FAILED:", e)
        return
    if clip is None:
        print("   Heard nothing (too quiet, wrong microphone, or blocked in Windows privacy settings).")
        return
    print(f"   Recorded {len(clip) / audio.SAMPLE_RATE:.1f}s of audio.")
    print("2) Recognising speech (first run downloads the model; this can take a minute)...")
    try:
        print("   I heard:", repr(stt.Transcriber().transcribe(clip)))
    except Exception as e:
        print("   FAILED:", e)
    print("3) Speaking...")
    speaker = tts.Speaker()
    try:
        speaker.speak("Hello, this is Aria. If you can hear this, speech output works.")
        print(f"   Done (voice engine: {speaker._backend}).")
    except Exception as e:
        print("   FAILED:", e)


def autostart(enable):
    try:
        import winreg
    except ImportError:
        print("Autostart is only available on Windows.")
        return
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
        if enable:
            py = sys.executable.replace("python.exe", "pythonw.exe")
            winreg.SetValueEx(key, "Aria", 0, winreg.REG_SZ, f'"{py}" "{cfg.ROOT / "main.py"}"')
            print("Aria will now start when you log in (no console window). Undo with --remove-autostart.")
        else:
            try:
                winreg.DeleteValue(key, "Aria")
                print("Autostart removed.")
            except FileNotFoundError:
                print("Autostart wasn't set.")


async def _amain(cli_only=False):
    import tools  # noqa: F401  registers every tool
    import db
    import notify
    import scheduler
    from agent import Agent
    from permissions import Audit, Gate

    agent = Agent(Gate(Audit()))
    if cli_only:
        from channels import cli
        await cli.run(agent)
        return

    loop, stop = asyncio.get_running_loop(), asyncio.Event()
    runner, app, tg = None, None, None
    tasks = [asyncio.create_task(scheduler.run(stop))]

    if cfg.ENABLE_VOICE:
        from voice.runner import VoiceRunner
        runner = VoiceRunner(loop, agent.run, None)
    if cfg.ENABLE_DESKTOP:
        try:
            import tkinter  # noqa: F401
            from channels.desktop import DesktopApp
            app = DesktopApp(agent, loop, stop, voice_trigger=(runner.trigger if runner else None))
            app.start()
        except ImportError as e:
            print(f"[warn] Desktop window unavailable ({e}). Running without it.")
    if runner:
        runner.channel.approver = app.channel if app else None     # approvals never happen by voice
        runner.status = app.voice_status if app else runner.status
        runner.start()
    if cfg.ENABLE_TELEGRAM and cfg.TELEGRAM_TOKEN:
        try:
            from channels import telegram_bot
            tg = telegram_bot.start(agent)
        except ImportError:
            print("[warn] Telegram needs: pip install python-telegram-bot")

    async def janitor():
        while not stop.is_set():
            if runner:
                runner.stt.unload_if_idle(cfg.MODEL_IDLE_SEC)
            try:
                await asyncio.wait_for(stop.wait(), 30)
            except asyncio.TimeoutError:
                pass
    tasks.append(asyncio.create_task(janitor()))

    print(f"{cfg.ASSISTANT_NAME} {VERSION} is running. "
          f"Window: {'on, press ' + cfg.HOTKEY if app else 'off'} | Telegram: {'on' if tg else 'off'} | "
          f"Voice: {'ready (turn on in Settings)' if runner else 'off'} | Ctrl+C to quit.")
    if not app and not tg:
        from channels import cli
        await cli.run(agent)
        stop.set()
    elif tg:
        async with tg:
            await tg.start()
            await tg.updater.start_polling()
            await stop.wait()
            await tg.updater.stop()
            await tg.stop()
    else:
        await stop.wait()
    for t in tasks:
        t.cancel()
    try:
        from tools import browser
        await browser.close()
    except Exception:
        pass


def main(argv):
    if "--version" in argv:
        print(f"Aria {VERSION}")
    elif "--help" in argv or "-h" in argv:
        print(__doc__)
    elif "--auth-google" in argv:
        import tools.calendar_tool as calendar_tool
        calendar_tool.authorize()
    elif "--backup-db" in argv:
        import db
        print("Backup saved:", db.manual_backup())
    elif "--briefing" in argv:
        import briefing
        print(briefing.render(briefing.build()))
    elif "--voice-test" in argv:
        voice_test()
    elif "--benchmark" in argv:
        import benchmark
        benchmark.run()
    elif "--install-autostart" in argv:
        autostart(True)
    elif "--remove-autostart" in argv:
        autostart(False)
    elif "--check-providers" in argv:
        import providers
        asyncio.run(providers.load().check())
    else:
        _check_env()
        try:
            asyncio.run(_amain(cli_only="--cli" in argv))
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main(sys.argv[1:])
