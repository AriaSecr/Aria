import asyncio
import smtplib
from email.message import EmailMessage

import config as cfg
from registry import tool, CONFIRM


def _send(to, subject, body):
    if not (cfg.SMTP_USER and cfg.SMTP_PASSWORD):
        return "ERROR: email is not configured (set SMTP_USER / SMTP_PASSWORD in .env)."
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = cfg.SMTP_USER, to, subject
    m.set_content(body)
    with smtplib.SMTP_SSL(cfg.SMTP_HOST, 465, timeout=30) as s:
        s.login(cfg.SMTP_USER, cfg.SMTP_PASSWORD)
        s.send_message(m)
    return f"Email sent to {to}."


@tool("email", CONFIRM, desc="Send an email from the user's own account. The user reviews the exact message before it sends.",
      params={"to": "Recipient address", "subject": "Subject", "body": "Plain-text body"},
      describe=lambda a: f"SEND EMAIL\nTo: {a.get('to')}\nSubject: {a.get('subject')}\n\n{a.get('body')}")
async def send_email(to: str, subject: str, body: str):
    return await asyncio.to_thread(_send, to, subject, body)
