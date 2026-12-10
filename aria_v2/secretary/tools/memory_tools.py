import memory
import settings
from registry import tool, AUTO, LOGGED, CONFIRM

CATS = ", ".join(memory.CATEGORIES)


@tool("memory", LOGGED,
      desc="Save a lasting fact about the user (preference, goal, project, routine, important event...). "
           "Skips duplicates automatically and asks the user's permission unless they turned that off.",
      params={"fact": "One short, self-contained sentence",
              "category": f"One of: {CATS}",
              "always_include": "True only for core facts needed in every chat",
              "force_new": "True to save even if a similar memory exists"})
async def remember(fact: str, category: str = "other", always_include: bool = False,
                   force_new: bool = False, ctx=None):
    if category not in memory.CATEGORIES:
        return f"ERROR: unknown category '{category}'. Use one of: {CATS}"
    status, row = memory.check(fact)
    if status == "duplicate":
        return f"Already remembered as #{row['id']}: \"{row['text']}\". Nothing saved."
    if status == "similar" and not force_new:
        return (f"A similar memory exists (#{row['id']}: \"{row['text']}\"). Use update_memory to change it, "
                "or call remember again with force_new=true if this is genuinely different.")
    if settings.get("memory.ask_before_saving"):
        if not await ctx.confirm(f"Save to memory [{category}]:\n\u201c{fact}\u201d"):
            return "USER DECLINED saving this memory."
    return f"Saved as memory #{memory.add(fact, category, always_include, source='aria')}."


@tool("memory", AUTO, desc="Search saved memories by keywords.", params={"query": "Keywords"})
def recall(query: str):
    r = memory.search(query, 8)
    return "\n".join(f"#{x['id']} [{x['category']}]: {x['text']}" for x in r) or "No matching memories."


@tool("memory", AUTO, desc="List saved memories, optionally for one category.", params={"category": f"Blank for all, or: {CATS}"})
def list_memories(category: str = ""):
    r = memory.list_all(category or None, 60)
    return "\n".join(f"#{x['id']} [{x['category']}]: {x['text']}" for x in r) or "No memories saved yet."


def _describe_update(a):
    old = memory.get(a.get("memory_id"))
    return f"Change memory #{a.get('memory_id')}:\nFROM: {old['text'] if old else '?'}\nTO:   {a.get('text')}"


@tool("memory", CONFIRM, desc="Edit an existing memory's text.", params={"memory_id": "Id from recall/list_memories", "text": "New text"},
      describe=_describe_update)
def update_memory(memory_id: int, text: str):
    return "Updated." if memory.update(memory_id, text) else "No memory with that id."


def _describe_forget(a):
    old = memory.get(a.get("memory_id"))
    return f"Permanently forget memory #{a.get('memory_id')}:\n\u201c{old['text'] if old else '?'}\u201d"


@tool("memory", CONFIRM, desc="Permanently delete a memory (when the user asks you to forget something).",
      params={"memory_id": "Id from recall/list_memories"}, describe=_describe_forget)
def forget(memory_id: int):
    return "Forgotten." if memory.remove(memory_id) else "No memory with that id."


@tool("memory", AUTO, desc="Search earlier conversations with the user for something they mentioned before.",
      params={"query": "Keywords"})
def search_past_chats(query: str):
    import conversation
    r = conversation.search(query, 5)
    return "\n".join(f"[{x['ts'][:16]}] {x['role']}: {x['content'][:300]}" for x in r) or "Nothing found in past chats."
