"""Let the user change Aria's behaviour by talking to it. Privacy-related settings always ask first."""
import settings
from registry import tool, AUTO, LOGGED


@tool("settings", AUTO, desc="Show Aria's settings (all, or those starting with a prefix such as 'voice', 'proactive', 'quiet').",
      params={"prefix": "Optional prefix"})
def show_settings(prefix: str = ""):
    rows = settings.describe_all(prefix)
    return "\n".join(f"{r['key']} = {r['value']}  \u2014 {r['description']}" for r in rows) or "No settings match."


@tool("settings", LOGGED, desc="Change a setting. Privacy settings (voice, camera, screen, awareness, local-only) ask the user to confirm.",
      params={"key": "Setting name, e.g. quiet.start", "value": "New value"})
async def change_setting(key: str, value: str, ctx=None):
    if key not in settings.SCHEMA:
        return f"ERROR: unknown setting '{key}'. Use show_settings to see them."
    try:
        v = settings.validate(key, value)
    except ValueError as e:
        return f"ERROR: {e}"
    if settings.is_sensitive(key):
        if not await ctx.confirm(f"Change privacy setting\n{key} \u2192 {v}\n({settings.SCHEMA[key][2]})"):
            return "USER DECLINED this change."
    settings.set_value(key, v)
    return f"{key} is now {v}."


@tool("settings", LOGGED, desc="Reset a setting to its default.", params={"key": "Setting name"})
async def reset_setting(key: str, ctx=None):
    if key not in settings.SCHEMA:
        return f"ERROR: unknown setting '{key}'."
    if settings.is_sensitive(key) and not await ctx.confirm(f"Reset privacy setting {key} to its default?"):
        return "USER DECLINED this change."
    settings.reset(key)
    return f"{key} reset to default ({settings.get(key)})."
