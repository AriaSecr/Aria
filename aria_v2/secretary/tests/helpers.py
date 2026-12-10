import asyncio

from channels.base import Channel


def make_channel(approve=True, name="test"):
    class Chan(Channel):
        prompts = []

        async def say(self, t):
            pass

        async def confirm(self, t):
            Chan.prompts.append(t)
            return approve
    Chan.name = name
    Chan.prompts = []
    return Chan


def run_tool(tool_name, args, approve=True):
    import tools  # noqa: F401  registers everything
    from permissions import Audit, Context, Gate
    Chan = make_channel(approve)
    audit = Audit()
    out = asyncio.run(Gate(audit).execute(tool_name, args, Context(Chan(), audit)))
    return out, Chan.prompts


def clean_db():
    import db
    for t in ("tasks", "reminders", "proactive_log", "routines", "focus_sessions", "projects", "settings", "events"):
        db.execute(f"DELETE FROM {t}")
