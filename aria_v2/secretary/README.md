# Aria 2.0 — your personal AI companion

Aria runs on your Windows laptop. An AI model is the brain, but ordinary Python code decides what it may actually
do. Free, local-first, privacy-conscious, built for 8GB of RAM.

## What is verified and what is not (read this first)

| Area | Status |
|---|---|
| Permission gate, file/app/git safety, memory, tasks, reminders, scheduler, quiet hours, briefing, settings, migrations/backups, date parsing, provider failover, Telegram authorisation, voice decision logic, CLI commands | **Automatically tested** (140+ tests, run `run_tests.bat`). Tests use fake clocks, fake models and stub servers. |
| Desktop window | Logic smoke-tested with a stand-in toolkit. **How it looks and feels is untested.** |
| Browser control (Playwright), real microphone, Whisper, Piper, wake word, webcam, Windows toasts, tray icon, hotkeys, Telegram live, Google Calendar, live AI providers | **Never run for real** (no Windows / hardware / internet in the build environment). The code around them is tested; the final connection needs your laptop. Use `--voice-test`, `--check-providers` and `--benchmark` to check pieces one at a time. |

## Upgrading from your existing copy

1. Extract this zip **over** your existing `secretary` folder (keep your `.env` and `venv`; neither is in the zip).
2. `venv\Scripts\activate`, then `pip install -r requirements.txt`.
3. Run `run_tests.bat`. Everything should say OK.
4. Start with `python main.py --cli`. On first start Aria **backs up your database** (`%USERPROFILE%\.secretary\backups\`) and then adds new tables. Your reminders, calendar events and memories are kept: old memories are *copied* into the new memory table and the old table is left untouched. Nothing is ever dropped.
5. Your existing `.env` provider settings keep working. For automatic failover between several free providers, copy `providers.example.json` to `providers.json` and run `python main.py --check-providers`.

## Talking to Aria

Just talk normally. Examples: "remind me tomorrow at 5pm to finish my coursework" · "what do I have today?" · "what have I been putting off?" · "move that to friday" · "let's continue the backend project" · "start a 25 minute focus session on essay" · "set a morning routine at 7:30am on weekdays" · "daily briefing" · "what's the git status of my project?".

If a date or time is ambiguous ("friday" said on a Friday, "at 5" with no am/pm) Aria **asks** instead of guessing.

Terminal commands that never use the AI (so you can always see and edit what Aria knows): `/memories`, `/remember`, `/edit`, `/forget`, `/tasks`, `/done`, `/settings`, `/set`, `/briefing`, `/incognito`, `/backup`, `/audit`, `/forget-chats`, `/help`.

## Settings (change by talking, in the Settings tab, or `/set key value`)

Personality preset · quiet hours · proactive nudges (**off by default**) and their limits/categories · where messages go (desktop, voice, both, Telegram) · daily briefing time and weather · voice mode/mic/speed/voice · camera, screen and window awareness (**all off by default**) · local-only mode · tools that must always ask · focus session length. Privacy settings marked 🔒 always ask you before they change.

Your personality lives in `%USERPROFILE%\.secretary\personality.md` — edit it any time.

## Privacy and safety in plain English

- **Off until you turn them on:** microphone, camera, screenshots, window awareness, proactive nudges.
- **Camera:** every single photo asks first, is analysed only by a model on this laptop, is never saved, and the status bar turns red while the camera is open. If the vision address isn't localhost, nothing is sent.
- **Always asks first:** sending email, deleting/moving/overwriting files, committing in git, closing apps, typing into other apps, saving or forgetting memories, form submits/bookings/payments in the browser, camera and screenshots.
- **Never allowed:** passwords/card/CVV/one-time-code fields (you fill those yourself), opening command prompts or PowerShell, running arbitrary commands, writing into `.git`, creating `.bat/.ps1/.exe`-type files, navigating the browser to localhost, your home network or file:// (checked before and after every redirect or click; images and scripts a page loads are not individually checked).
- **Voice can never approve anything.** Approvals appear on screen (or Telegram), so a video or a visitor can't say "yes" for you.
- **Web pages, files, git output and images are treated as untrusted.** After Aria reads one, anything touching your data needs your approval (this blocks "hidden instruction" attacks).
- **Audit log** (`audit.log`, tamper-evident chain). Camera/screen/window content is never written to it.
- **Incognito:** `/incognito on` stops saving chats.

## Voice (optional)

1. `pip install -r requirements-voice.txt`
2. For a natural voice: `python -m piper.download_voices en_GB-alan-medium --data-dir "%USERPROFILE%\.secretary\voices"` (if flags differ on your version, `python -m piper --help`). Without Piper, Windows' built-in voice is used.
3. `python main.py --voice-test` — checks mic, speech recognition and speech output one by one.
4. Turn it on: `/set voice.enabled on`. Modes (`voice.mode`): `push_to_talk` (hotkey Ctrl+Alt+V), `continuous` (keeps conversing until you say "stop listening" or go quiet), `wake_word`.
5. Interrupting Aria while it talks (`voice.barge_in`) **needs headphones**, otherwise it hears itself.
Speech recognition loads only when needed and unloads after idle time.

## Vision (optional)

`pip install -r requirements-vision.txt`, install Ollama, `ollama pull moondream`, then `/set camera.enabled on`. Each use still asks. Expect it to be slow on CPU (many seconds per image): on-demand snapshots only, no live video.

## Telegram (optional)

Create a bot with @BotFather, put the token in `.env`, start Aria, message the bot to get your numeric id, put it in `TELEGRAM_OWNER_ID`, restart. Until then it refuses everyone. Works in private chat only.

## Memory on an 8GB laptop

Only one heavy thing runs at a time. The browser closes after a few idle minutes, speech recognition unloads when idle, a local vision model unloads right after each answer. A small local model (e.g. `qwen2.5:3b`) works as an offline fallback but is noticeably less capable than the cloud models.

## Developer notes

- Run tests: `run_tests.bat` (or `python -m unittest discover -s tests -t . -p "test_*.py"`). Tests use a temporary data folder and can never touch your real data.
- Add a tool: write a function in `tools/` with `@tool(group, tier, desc=...)` and import it in `tools/__init__.py`. Tiers: AUTO (read-only), LOGGED (reversible), CONFIRM (always ask), NEVER. Mark tools that return outside content `untrusted=True` and tools handling private content `private=True`.
- Database changes: add a migration in `migrations.py` (additive only; a backup is taken automatically).

## Known limits

- Date parsing covers common English phrases, not everything; unclear input produces a question, never a guess.
- Local-model quality on this CPU is limited; cloud models are better but free tiers can change or run out.
- Chat summaries aren't generated; Aria searches past chats instead (`search_past_chats`).
- Dev help is read-only git plus add/commit; there is deliberately **no** "run any command" tool.
- Reservations depend on each website cooperating; CAPTCHAs, logins and payments are handed to you.
