"""Provider pool: an ordered list of OpenAI-compatible chat endpoints with automatic failover.

How context survives a switch
- The pool is stateless. Every call receives the FULL message list the agent has built (system
  prompt with profile + retrieved memories, recent history, and any tool calls/results from the
  task in progress), so provider B continues exactly where provider A stopped, even mid-task.
- Profile and memories live on disk in this app, not inside any provider.

Failure handling (per provider, tracked independently)
- 429 rate/quota  -> cooldown (honours Retry-After, else 60s doubling up to 1h)
- 5xx / timeout / network -> short cooldown (30s doubling up to 10min)
- 401/403 bad key, 404 bad model -> disabled until restart, with a printed reason
- 402 out of credit -> 6h cooldown
- 400 (e.g. context too long) -> try the next provider, no penalty
Providers are always tried in file order, so your best model resumes automatically when its
cooldown ends. Nothing here creates accounts or rotates keys of one provider to dodge its limits.
"""
import asyncio
import hashlib
import json
import os
import time

import config as cfg

_now = time.monotonic   # indirection so tests can fake the clock


class AllProvidersFailed(RuntimeError):
    pass


class Provider:
    def __init__(self, name, base_url, model, api_key="", tools=True, max_chars=24000, timeout=60, local=False):
        self.name, self.base_url, self.model = name, base_url, model
        self.local = local or any(h in base_url for h in ("://localhost", "://127.0.0.1", "://[::1]"))
        self._api_key = api_key           # never printed or logged
        self.tools, self.max_chars, self.timeout = tools, max_chars, timeout
        self.until, self.fails, self.disabled, self.reason = 0.0, 0, False, ""
        self._client = None

    def client(self):
        if self._client is None:
            from openai import AsyncOpenAI
            # max_retries=0: the pool decides about retries/failover, not the SDK.
            self._client = AsyncOpenAI(base_url=self.base_url, api_key=self._api_key or "none",
                                       timeout=self.timeout, max_retries=0)
        return self._client

    def available(self, now):
        return not self.disabled and now >= self.until


def _local_only():
    try:
        import settings
        return settings.get("llm.local_only")
    except Exception:
        return False


def classify(e):
    """Map an exception from the OpenAI SDK (or similar) to (kind, retry_after_seconds)."""
    status = getattr(e, "status_code", None)
    name = type(e).__name__
    retry_after = None
    try:
        ra = e.response.headers.get("retry-after")
        retry_after = float(ra) if ra else None
    except Exception:
        pass
    if status == 429:
        return "rate", retry_after
    if status in (401, 403):
        return "auth", None
    if status == 402:
        return "credit", None
    if status == 404:
        return "missing", None
    if status in (400, 413, 422):
        return "bad_request", None
    if (status and status >= 500) or status == 408:
        return "server", retry_after
    if "Timeout" in name or "Connection" in name or isinstance(e, (asyncio.TimeoutError, OSError)):
        return "network", None
    return "other", None


def _norm_id(i):
    # Some providers (e.g. Mistral) require 9-char alphanumeric tool-call ids; others accept
    # anything. Normalising ids deterministically keeps assistant/tool pairs matched everywhere.
    return "c" + hashlib.sha1(str(i).encode()).hexdigest()[:8]


def _size(m):
    n = len(str(m.get("content") or ""))
    for tc in m.get("tool_calls") or []:
        n += len(tc["function"].get("arguments") or "")
    return n


def prepare(messages, max_chars):
    """Copy messages, normalise tool ids, and shrink to fit a provider's input budget."""
    out = []
    for m in messages:
        m = dict(m)
        if m.get("tool_call_id"):
            m["tool_call_id"] = _norm_id(m["tool_call_id"])
        if m.get("tool_calls"):
            m["tool_calls"] = [{**tc, "id": _norm_id(tc["id"])} for tc in m["tool_calls"]]
        out.append(m)

    def total():
        return sum(_size(m) for m in out)

    # 1) shrink the biggest tool results first (keep the head, which is the useful part)
    while total() > max_chars:
        big = max((m for m in out if m.get("role") == "tool"), key=_size, default=None)
        if big is None or _size(big) <= 800:
            break
        big["content"] = str(big["content"])[:max(800, _size(big) // 2)] + "\n...[trimmed to fit]"
    # 2) then drop the oldest plain history turns (never the system prompt or the current task)
    last_user = max((i for i, m in enumerate(out) if m.get("role") == "user"), default=0)
    while total() > max_chars and 1 < last_user:
        out.pop(1)
        last_user -= 1
    return out


class ProviderPool:
    def __init__(self, providers, on_event=None):
        self.providers = providers
        self.on_event = on_event or (lambda event, **d: None)
        self.last_ok = None

    # ---- bookkeeping ----
    def _penalize(self, p, e):
        kind, ra = classify(e)
        now = _now()
        if kind == "auth":
            p.disabled, p.reason = True, "key rejected (401/403) - check the key in .env"
        elif kind == "missing":
            p.disabled, p.reason = True, "model/endpoint not found (404) - fix the model id in providers.json"
        elif kind == "credit":
            p.until, p.reason = now + 6 * 3600, "out of credit/quota (402)"
        elif kind == "rate":
            p.fails += 1
            p.until = now + min(ra if ra else min(3600, 60 * 2 ** (p.fails - 1)), 6 * 3600)
            p.reason = "rate/quota limited (429)"
        elif kind in ("server", "network"):
            p.fails += 1
            p.until = now + min(600, 30 * 2 ** (p.fails - 1))
            p.reason = "unreachable or erroring"
        elif kind == "other":
            p.until, p.reason = now + 60, f"unexpected error ({type(e).__name__})"
        else:  # bad_request: no penalty
            p.reason = "request rejected (400)"
        if kind != "bad_request":
            self.on_event("provider_problem", provider=p.name, kind=kind, reason=p.reason)
            print(f"[providers] {p.name}: {p.reason}")
        return kind

    def _ok(self, p):
        p.fails, p.reason = 0, ""
        if self.last_ok and self.last_ok != p.name:
            self.on_event("provider_switch", frm=self.last_ok, to=p.name)
            print(f"[providers] switched {self.last_ok} -> {p.name}")
        self.last_ok = p.name

    def _soonest_wait(self):
        now = _now()
        waits = [p.until - now for p in self.providers if not p.disabled and p.until > now]
        return min(waits) if waits else None

    def status(self):
        now = _now()
        rows = []
        for p in self.providers:
            state = ("disabled" if p.disabled else
                     f"cooling {int(p.until - now)}s" if p.until > now else "ready")
            rows.append({"name": p.name, "model": p.model, "state": state, "note": p.reason})
        return rows

    # ---- main entry ----
    async def complete(self, messages, tools=None, **kw):
        errors = []
        for attempt in range(2):
            for p in self.providers:
                if not p.available(_now()) or (tools and not p.tools) or (_local_only() and not p.local):
                    continue
                payload = {"model": p.model, "messages": prepare(messages, p.max_chars), **kw}
                if tools:
                    payload.update(tools=tools, tool_choice="auto")
                try:
                    resp = await p.client().chat.completions.create(**payload)
                except Exception as e:   # CancelledError is not an Exception, so it still propagates
                    errors.append(f"{p.name}: {self._penalize(p, e)}")
                    continue
                self._ok(p)
                return resp
            wait = self._soonest_wait()
            if attempt == 0 and wait is not None and wait <= 15:
                await asyncio.sleep(wait + 0.5)    # a short cooldown is about to expire
                continue
            break
        detail = "; ".join(errors) or "no provider was available"
        raise AllProvidersFailed(f"Every AI provider is busy or down ({detail}). "
                                 "Try again in a minute, or add another provider to providers.json.")

    async def check(self):
        """Ping every provider (ignoring cooldowns) so wrong model ids/keys show up immediately."""
        probe = [{"role": "user", "content": "Reply with the single word OK."}]
        tool = [{"type": "function", "function": {"name": "ping", "description": "test",
                 "parameters": {"type": "object", "properties": {}, "required": []}}}]
        for p in self.providers:
            line = f"{p.name:12s} {p.model:42s} "
            try:
                await p.client().chat.completions.create(model=p.model, messages=probe, max_tokens=8)
                line += "chat OK"
            except Exception as e:
                kind, _ = classify(e)
                print(line + f"FAILED ({kind}: {type(e).__name__})")
                continue
            try:
                await p.client().chat.completions.create(model=p.model, messages=probe, max_tokens=8,
                                                         tools=tool, tool_choice="auto")
                line += ", tools OK"
            except Exception as e:
                line += f", tools FAILED ({classify(e)[0]}) -> set \"tools\": false for it"
            print(line)


def _legacy_spec():
    """Old single-provider .env settings still work if there is no providers.json."""
    spec = []
    if cfg.LLM_API_KEY:
        spec.append({"name": "primary", "base_url": cfg.LLM_BASE_URL, "model": cfg.LLM_MODEL,
                     "_key": cfg.LLM_API_KEY})
    if cfg.FALLBACK_BASE_URL:
        spec.append({"name": "local-fallback", "base_url": cfg.FALLBACK_BASE_URL,
                     "model": cfg.FALLBACK_MODEL, "local": True, "max_chars": 8000})
    return spec


def load(on_event=None, quiet=False, path=None):
    spec, src = None, None
    for cand in ([path] if path else [cfg.DATA / "providers.json", cfg.ROOT / "providers.json"]):
        if cand and os.path.exists(cand):
            spec, src = json.load(open(cand, encoding="utf-8")).get("providers", []), cand
            break
    if spec is None:
        spec, src = _legacy_spec(), ".env (legacy single provider)"
    providers, seen = [], set()
    for s in spec:
        name = s.get("name", "?")
        if s.get("enabled", True) is False or name in seen:
            continue
        key = s.get("_key") or os.getenv(s.get("api_key_env", ""), "").strip()
        if not key and not s.get("local"):
            if not quiet:
                print(f"[providers] skipping {name}: no key set in {s.get('api_key_env') or '.env'}")
            continue
        providers.append(Provider(name, s["base_url"], s["model"], key or "local",
                                  tools=s.get("tools", True), max_chars=int(s.get("max_chars", 24000)),
                                  timeout=int(s.get("timeout", 120 if s.get("local") else 60)), local=bool(s.get("local"))))
        seen.add(name)
    if not quiet:
        print(f"[providers] {len(providers)} provider(s) from {src}: "
              + ", ".join(p.name for p in providers))
    return ProviderPool(providers, on_event)
