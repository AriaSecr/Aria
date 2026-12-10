"""Tool registry. A tool = a Python function + a risk tier + a group (for routing)."""
import inspect
from dataclasses import dataclass
from typing import Callable, Optional

AUTO, LOGGED, CONFIRM, NEVER = 0, 1, 2, 3   # risk tiers
TYPEMAP = {str: "string", int: "integer", float: "number", bool: "boolean"}


@dataclass
class Tool:
    name: str
    fn: Callable
    group: str
    tier: int
    schema: dict
    sig: inspect.Signature
    describe: Optional[Callable]
    untrusted: bool      # returns external content (web/files) -> taints the run
    sandboxed: bool      # acts only inside the browser sandbox (exempt from taint bump)
    wants_ctx: bool
    private: bool = False   # keep args/results out of the audit log (camera, screen, active window)

    def bind(self, args, ctx):
        args = dict(args)
        for k, p in self.sig.parameters.items():   # small models often send "7" for 7
            if k in args and p.annotation in (int, float, bool) and isinstance(args[k], str):
                v = args[k].strip()
                if p.annotation is bool:
                    args[k] = v.lower() in ("1", "true", "yes")
                else:
                    try:
                        args[k] = p.annotation(v)
                    except ValueError:
                        pass
        if self.wants_ctx:
            args["ctx"] = ctx
        b = self.sig.bind(**args)
        b.apply_defaults()
        return b


TOOLS: dict = {}


def tool(group, tier=AUTO, *, desc, params=None, describe=None, untrusted=False, sandboxed=False, private=False):
    def deco(fn):
        sig = inspect.signature(fn)
        props, required = {}, []
        for n, p in sig.parameters.items():
            if n == "ctx":
                continue
            props[n] = {"type": TYPEMAP.get(p.annotation, "string"),
                        "description": (params or {}).get(n, n)}
            if p.default is inspect.Parameter.empty:
                required.append(n)
        schema = {"type": "function", "function": {
            "name": fn.__name__, "description": desc,
            "parameters": {"type": "object", "properties": props, "required": required}}}
        TOOLS[fn.__name__] = Tool(fn.__name__, fn, group, tier, schema, sig, describe,
                                  untrusted, sandboxed, "ctx" in sig.parameters, private)
        return fn
    return deco


def schemas_for(groups):
    return [t.schema for t in TOOLS.values() if t.group in groups]


def all_groups():
    return {t.group for t in TOOLS.values()}
