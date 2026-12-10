"""Measures what YOUR laptop can actually do, so decisions are based on numbers, not guesses.
Run:  python main.py --benchmark     (needs Ollama running for the model-speed part)"""
import ctypes
import time

import config as cfg
import settings
import vision


def free_ram_gb():
    """Available RAM in GB on Windows (None elsewhere)."""
    try:
        class MEM(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("avail", ctypes.c_ulonglong), ("tpf", ctypes.c_ulonglong), ("apf", ctypes.c_ulonglong),
                        ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong), ("ave", ctypes.c_ulonglong)]
        m = MEM()
        m.length = ctypes.sizeof(MEM)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return round(m.avail / 2 ** 30, 2)
    except Exception:
        return None


def ollama_speed(model, endpoint=None, post=None):
    """Tokens per second for a local Ollama model (the model unloads afterwards)."""
    endpoint = (endpoint or settings.get("vision.endpoint")).rstrip("/")
    if not vision.endpoint_is_local(endpoint):
        raise PermissionError("Benchmark only talks to a model on this computer.")
    payload = {"model": model, "stream": False, "keep_alive": 0, "options": {"num_predict": 60},
               "messages": [{"role": "user", "content": "Write two sentences about the sea."}]}
    t0 = time.time()
    data = (post or vision._post)(f"{endpoint}/api/chat", payload)
    wall = time.time() - t0
    tps = data["eval_count"] / (data["eval_duration"] / 1e9)
    return {"tokens_per_second": round(tps, 1), "total_seconds": round(wall, 1), "reply_tokens": data["eval_count"]}


def run():
    print("ARIA HARDWARE BENCHMARK\n")
    print(f"Free RAM now: {free_ram_gb()} GB (close other apps for a fair test)")
    model = cfg.FALLBACK_MODEL
    print(f"\nLocal model '{model}' (Ollama):")
    try:
        r = ollama_speed(model)
        print(f"  {r['tokens_per_second']} tokens/second ({r['reply_tokens']} tokens in {r['total_seconds']}s incl. loading)")
        print("  Rule of thumb: under ~5 tokens/s feels slow for chat; 10+ is comfortable.")
        print(f"Free RAM after: {free_ram_gb()} GB")
    except Exception as e:
        print(f"  Couldn't measure ({e}). Is Ollama running, and did you run: ollama pull {model} ?")
    print("\nSpeech recognition and speech output: run  python main.py --voice-test")
