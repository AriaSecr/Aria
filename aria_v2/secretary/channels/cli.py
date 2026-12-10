"""Plain terminal chat, plus slash-commands that work WITHOUT the AI (so you can always inspect/edit your
memories, tasks and settings yourself, even offline)."""
import asyncio

import config as cfg
import conversation
import db
import memory
import settings
from channels.base import Channel

HELP = """Talk to Aria normally, or use commands (these never go through the AI):
  /memories [category]       list what Aria remembers          /forget <id>      delete a memory
  /remember <category> text  save a memory yourself            /edit <id> text   change a memory
  /tasks [view]              open|today|overdue|upcoming|postponed|done|all     /done <id>   complete a task
  /settings [prefix]         show settings                     /set <key> <value>  change a setting
  /briefing                  today's briefing                  /incognito on|off   stop/start saving chats
  /backup                    back up the database now          /audit [n]          last n audit entries
  /forget-chats              delete the saved chat history     /help  /quit"""


class CLIChannel(Channel):
    name = "cli"

    async def say(self, text):
        print(f"\n{cfg.ASSISTANT_NAME}: {text}")

    async def confirm(self, text):
        print("\n--- APPROVAL NEEDED ---\n" + text)
        ans = await asyncio.to_thread(input, "Approve? [y/N] ")
        return ans.strip().lower() in ("y", "yes")


def command(line):
    """Run a /command. Returns the text to print, or None to quit."""
    parts = line.strip().split(maxsplit=2)
    cmd, args = parts[0].lower(), parts[1:]
    try:
        if cmd in ("/quit", "/exit"):
            return None
        if cmd == "/help":
            return HELP
        if cmd == "/memories":
            rows = memory.list_all(args[0] if args else None, 100)
            return "\n".join(f"#{r['id']} [{r['category']}] {r['text']}" for r in rows) or "No memories yet."
        if cmd == "/forget":
            return "Forgotten." if memory.remove(int(args[0])) else "No memory with that id."
        if cmd == "/remember":
            if len(args) < 2:
                return f"Usage: /remember <category> <text>   categories: {', '.join(memory.CATEGORIES)}"
            status, row = memory.check(args[1])
            if status == "duplicate":
                return f"Already remembered as #{row['id']}."
            if status == "similar":
                return f"A similar memory exists (#{row['id']}: {row['text']}). Use /edit {row['id']} <new text> to change it."
            return f"Saved as #{memory.add(args[1], args[0], source='user')}."
        if cmd == "/edit":
            return "Updated." if memory.update(int(args[0]), args[1]) else "No memory with that id."
        if cmd == "/tasks":
            from tools.tasks_tools import list_tasks
            return list_tasks(args[0] if args else "open")
        if cmd == "/done":
            from tools.tasks_tools import complete_task
            return complete_task(int(args[0]))
        if cmd == "/settings":
            return "\n".join(f"{r['key']} = {r['value']}   ({r['description']})" for r in settings.describe_all(args[0] if args else ""))
        if cmd == "/set":
            if len(args) < 2:
                return "Usage: /set <key> <value>"
            return f"{args[0]} = {settings.set_value(args[0], args[1])}"
        if cmd == "/briefing":
            import briefing
            return briefing.render(briefing.build())
        if cmd == "/incognito":
            on = (args[0].lower() if args else "on") in ("on", "yes", "1")
            settings.set_value("conversation.save", "off" if on else "on")
            return "Incognito ON: chats are not saved." if on else "Incognito OFF: chats are saved."
        if cmd == "/backup":
            return f"Backup saved: {db.manual_backup()}"
        if cmd == "/audit":
            n = int(args[0]) if args else 15
            lines = (cfg.DATA / "audit.log").read_text(encoding="utf-8").splitlines()[-n:]
            return "\n".join(lines)
        if cmd == "/forget-chats":
            conversation.delete_all_saved()
            return "Saved chat history deleted."
    except (ValueError, KeyError, IndexError) as e:
        return f"Couldn't do that: {e}. Try /help"
    return f"Unknown command {cmd}. Try /help"


async def run(agent):
    chan = CLIChannel()
    print(f"{cfg.ASSISTANT_NAME} is ready. Type a message, or /help. ('/quit' to leave)\n")
    while True:
        text = (await asyncio.to_thread(input, "You: ")).strip()
        if not text:
            continue
        if text.startswith("/"):
            out = command(text)
            if out is None:
                return
            print(out)
            continue
        try:
            reply = await agent.run(text, chan)
        except Exception as e:
            reply = f"Sorry, something went wrong: {e}"
        print(f"\n{cfg.ASSISTANT_NAME}: {reply}\n")
