"""Shared helper: turn what the user said into a date, or a question to ask them."""
import dtparse


class Clarify(Exception):
    pass


def resolve(text, need_time=False):
    r = dtparse.parse(text)
    if r.question:
        raise Clarify(r.question)
    if r.error:
        raise Clarify(r.error)
    if need_time and r.date_only:
        raise Clarify(f"What time on {r.dt:%a %d %b}?")
    return r


def needs(c):
    return f"NEEDS CLARIFICATION - ask the user, don't guess: {c}"
