"""Offline tests for provider failover. Run: python tests/test_providers.py"""
import asyncio, json, os, sys, tempfile, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import providers as P

class HTTPErr(Exception):
    def __init__(self, status, retry_after=None):
        self.status_code = status
        self.response = types.SimpleNamespace(headers={"retry-after": str(retry_after)} if retry_after else {})
class ConnectionError_(Exception): pass
ConnectionError_.__name__ = "APIConnectionError"

def resp(text="hi", tool_calls=None):
    return types.SimpleNamespace(choices=[types.SimpleNamespace(
        message=types.SimpleNamespace(content=text, tool_calls=tool_calls))])

class Fake:
    """Scripted client: pops the next outcome (exception or response) per call and records requests."""
    def __init__(self, *outcomes): self.outcomes, self.seen = list(outcomes), []
        
    @property
    def chat(self): return types.SimpleNamespace(completions=self)
    async def create(self, **kw):
        self.seen.append(kw)
        o = self.outcomes.pop(0) if self.outcomes else resp()
        if isinstance(o, Exception): raise o
        return o

def mk(name, fake, **kw):
    p = P.Provider(name, "http://x", "m-" + name, "k", **kw); p._client = types.SimpleNamespace(chat=fake.chat); p.fake = fake
    return p

clock = [1000.0]
P._now = lambda: clock[0]
events = []
def pool(*ps): return P.ProviderPool(list(ps), on_event=lambda e, **d: events.append((e, d)))
MSGS = [{"role": "system", "content": "profile: allergic to peanuts"}, {"role": "user", "content": "book dinner"}]
ok = True
def check(label, cond):
    global ok; ok &= bool(cond); print(("PASS " if cond else "FAIL ") + label)

async def main():
    # 1. rate limit -> failover, same context, cooldown honoured, then primary returns
    a, b = mk("a", Fake(HTTPErr(429, 120))), mk("b", Fake())
    pl = pool(a, b)
    r = await pl.complete(MSGS)
    check("429 on A -> answered by B", r.choices[0].message.content == "hi" and len(b.fake.seen) == 1)
    check("B received identical context (system prompt + user msg)", b.fake.seen[0]["messages"] == MSGS)
    check("no switch event on the first-ever success", ("provider_switch" not in [e for e, _ in events]))  # first success: no 'from' yet
    await pl.complete(MSGS)
    check("A skipped while cooling down (Retry-After 120s)", len(a.fake.seen) == 1 and len(b.fake.seen) == 2)
    clock[0] += 121
    a.fake.outcomes.append(resp("from A"))
    r = await pl.complete(MSGS)
    check("A resumes after cooldown (priority order)", r.choices[0].message.content == "from A")
    check("switch B->A recorded", ("provider_switch", {"frm": "b", "to": "a"}) in events)

    # 2. auth / missing model disable permanently
    a, b = mk("a", Fake(HTTPErr(401))), mk("b", Fake(HTTPErr(404))); c = mk("c", Fake())
    pl = pool(a, b, c); await pl.complete(MSGS); clock[0] += 10**6
    await pl.complete(MSGS)
    check("401 and 404 providers disabled for good", a.disabled and b.disabled and len(a.fake.seen) == 1 and len(b.fake.seen) == 1)

    # 3. bad request: next provider, no penalty
    a, b = mk("a", Fake(HTTPErr(400))), mk("b", Fake()); pl = pool(a, b)
    await pl.complete(MSGS); await pl.complete(MSGS)
    check("400 -> no cooldown on A (retried next call)", len(a.fake.seen) == 2 and not a.disabled)

    # 4. network/server errors -> short cooldown, doubling
    a, b = mk("a", Fake(ConnectionError_(), ConnectionError_())), mk("b", Fake()); pl = pool(a, b)
    await pl.complete(MSGS); first = a.until - clock[0]
    clock[0] += 31; await pl.complete(MSGS); second = a.until - clock[0]
    check(f"network cooldown 30s then 60s ({first:.0f}s, {second:.0f}s)", first == 30 and second == 60)

    # 5. everything down -> clear error, no crash
    a, b = mk("a", Fake(HTTPErr(429))), mk("b", Fake(HTTPErr(500)))
    try: await pool(a, b).complete(MSGS); check("all-failed raises", False)
    except P.AllProvidersFailed as e: check("all providers down -> AllProvidersFailed with details", "a: rate" in str(e) and "b: server" in str(e))

    # 6. no-tools provider skipped when tools requested, used otherwise
    a, b = mk("a", Fake(), tools=False), mk("b", Fake()); pl = pool(a, b)
    await pl.complete(MSGS, tools=[{"type": "function"}])
    check("tools=false provider skipped for tool requests", len(a.fake.seen) == 0 and len(b.fake.seen) == 1)
    await pl.complete(MSGS)
    check("...but used for plain chat", len(a.fake.seen) == 1)

    # 7. mid-task failover: tool-call ids normalised so any provider accepts the history
    hist = MSGS + [{"role": "assistant", "content": "", "tool_calls": [{"id": "call_0_0", "type": "function", "function": {"name": "t", "arguments": "{}"}}]},
                   {"role": "tool", "tool_call_id": "call_0_0", "content": "result"}]
    a = mk("a", Fake()); await pool(a).complete(hist)
    sent = a.fake.seen[0]["messages"]
    tid, rid = sent[2]["tool_calls"][0]["id"], sent[3]["tool_call_id"]
    check("tool-call id is 9 alphanumeric chars and still matches its result", tid == rid and len(tid) == 9 and tid.isalnum())
    check("original messages not mutated", hist[2]["tool_calls"][0]["id"] == "call_0_0")

    # 8. context fitting for small-context providers
    big = MSGS[:1] + [{"role": "user", "content": f"old {i}" * 50} for i in range(6)] + [{"role": "user", "content": "CURRENT TASK"}] \
        + [{"role": "tool", "tool_call_id": "x", "content": "Z" * 20000}]
    fitted = P.prepare(big, 3000)
    check("oversized tool result trimmed and old history dropped to fit", sum(P._size(m) for m in fitted) <= 3000)
    check("system prompt and current task preserved", fitted[0]["content"].startswith("profile") and any(m["content"] == "CURRENT TASK" for m in fitted))

    # 9. loading: keys missing -> skipped; legacy keys never appear in status
    spec = {"providers": [{"name": "g", "base_url": "http://g", "model": "m", "api_key_env": "T_G"},
                          {"name": "h", "base_url": "http://h", "model": "m", "api_key_env": "T_H"},
                          {"name": "l", "base_url": "http://l", "model": "m", "local": True},
                          {"name": "off", "base_url": "http://o", "model": "m", "api_key_env": "T_G", "enabled": False}]}
    f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False); json.dump(spec, f); f.close()
    os.environ["T_G"] = "SECRET-VALUE"; os.environ.pop("T_H", None)
    pl = P.load(quiet=True, path=f.name)
    check("providers without keys/disabled skipped; local kept", [p.name for p in pl.providers] == ["g", "l"])
    check("API key never exposed by status()", "SECRET-VALUE" not in json.dumps(pl.status()))

    # 10. end-to-end through the real Agent loop: provider dies mid-task, task still completes
    import tools.memory_tools  # registers 'recall'
    from agent import Agent
    from permissions import Gate, Audit
    from channels.base import Channel
    tc = types.SimpleNamespace(id="call_x", function=types.SimpleNamespace(name="recall", arguments='{"query": "peanuts"}'))
    a = mk("a", Fake(resp("", [tc]), HTTPErr(429)))          # A: asks for a tool, then hits its quota
    b = mk("b", Fake(resp("You are allergic to peanuts.")))   # B: must finish the job
    class Chan(Channel):
        name = "t"
        async def say(self, t): pass
    ag = Agent(Gate(Audit()), pool=pool(a, b))
    out = await ag.run("what am I allergic to?", Chan())
    check("task finished by B after A died mid-task", out == "You are allergic to peanuts.")
    check("B saw the tool call and its result from A's step", any(m.get("role") == "tool" for m in b.fake.seen[0]["messages"]))

asyncio.run(main())
print("\nALL PASSED" if ok else "\nSOME FAILED"); sys.exit(0 if ok else 1)
