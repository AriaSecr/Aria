"""Phone access via a Telegram bot: chat with Aria, get reminders and nudges, tap Approve/Decline.

SECURITY
- TELEGRAM_OWNER_ID unset or 0 => the channel refuses EVERYONE (fails closed, never open).
- Every message, command and button press is checked against the owner id AND must come from a private chat
  (so a group can never see or press your approval buttons). Strangers get a generic refusal.
NO DEADLOCK: the handler starts the agent as a background task and returns immediately. (If the handler waited
for the agent, Telegram's update loop could not deliver your 'Approve' tap, and approvals would time out.)
"""
import asyncio

import config as cfg
import notify
from channels.base import Channel

_pending = {}     # approval id -> Future
_app = None
_tasks = set()


def _keyboard(cid):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup([[InlineKeyboardButton("\u2705 Approve", callback_data=f"y|{cid}"),
                                  InlineKeyboardButton("\u274c Decline", callback_data=f"n|{cid}")]])


class TelegramChannel(Channel):
    name = "telegram"

    def __init__(self, chat_id):
        self.chat_id = chat_id

    async def say(self, text):
        await _app.bot.send_message(self.chat_id, text[:4000])

    async def confirm(self, text):
        loop = asyncio.get_running_loop()
        cid = f"{self.chat_id}:{len(_pending)}:{loop.time()}"
        fut = loop.create_future()
        _pending[cid] = fut
        await _app.bot.send_message(self.chat_id, f"Approve this action?\n\n{text[:3500]}", reply_markup=_keyboard(cid))
        try:
            return await fut
        finally:
            _pending.pop(cid, None)


def _authorized(update) -> bool:
    if not cfg.TELEGRAM_OWNER_ID:
        return False
    chat = update.effective_chat
    if chat is None or chat.type != "private":
        return False
    user = update.effective_user
    return user is not None and user.id == cfg.TELEGRAM_OWNER_ID


async def _deny(update):
    if update.message:
        uid = update.effective_user.id if update.effective_user else "unknown"
        if not cfg.TELEGRAM_OWNER_ID:
            await update.message.reply_text(f"This assistant isn't linked to an owner yet. Your Telegram id is {uid}. "
                                            "Put it in TELEGRAM_OWNER_ID in .env and restart to enable remote access.")
        else:
            await update.message.reply_text("Not authorized.")


async def _run(agent, chan, text, reply):
    try:
        out = await agent.run(text, chan)
    except Exception as e:
        out = f"Sorry, something went wrong: {e}"
    await reply(out[:4000])


async def handle_message(update, agent):
    if not _authorized(update):
        await _deny(update)
        return
    chan = TelegramChannel(update.effective_chat.id)
    task = asyncio.create_task(_run(agent, chan, update.message.text, update.message.reply_text))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)      # return NOW so button presses can be processed


async def handle_command(update, name):
    if not _authorized(update):
        await _deny(update)
        return
    if name == "tasks":
        from tools.tasks_tools import list_tasks
        text = await asyncio.to_thread(list_tasks, "open")
    elif name == "briefing":
        import briefing
        text = await asyncio.to_thread(lambda: briefing.render(briefing.build()))
    elif name == "reset":
        import conversation
        conversation.reset_session()
        text = "Fresh start (saved history is untouched)."
    else:
        text = "Hi, I'm Aria. Just message me. Commands: /tasks /briefing /reset"
    await update.message.reply_text(text[:4000])


async def handle_button(update):
    q = update.callback_query
    if not _authorized(update):
        await q.answer("Not authorized.", show_alert=True)   # private alert; owner's pending approval untouched
        return
    await q.answer()
    decision, cid = q.data.split("|", 1)
    fut = _pending.get(cid)
    if fut and not fut.done():
        fut.set_result(decision == "y")
    await q.edit_message_reply_markup(reply_markup=None)
    await q.edit_message_text(q.message.text + ("\n\n\u2705 Approved" if decision == "y" else "\n\n\u274c Declined"))


def start(agent):
    global _app
    if not cfg.TELEGRAM_TOKEN:
        print("[telegram] TELEGRAM_TOKEN not set; phone channel disabled.")
        return None
    if not cfg.TELEGRAM_OWNER_ID:
        print("[telegram] TELEGRAM_OWNER_ID is not set. The bot will start but refuse everyone until it is set: "
              "message the bot once, note the id it replies with, put it in .env, restart.")
    from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

    _app = Application.builder().token(cfg.TELEGRAM_TOKEN).concurrent_updates(True).build()

    async def on_msg(update, ctx):
        await handle_message(update, agent)

    async def on_cmd(update, ctx):
        await handle_command(update, update.message.text.split()[0][1:].split("@")[0].lower())

    async def on_btn(update, ctx):
        await handle_button(update)

    _app.add_handler(CommandHandler(["start", "tasks", "briefing", "reset"], on_cmd))
    _app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_msg))
    _app.add_handler(CallbackQueryHandler(on_btn))

    async def sink(text):
        if cfg.TELEGRAM_OWNER_ID:
            await _app.bot.send_message(cfg.TELEGRAM_OWNER_ID, text[:4000])
    notify.register(sink, "telegram")
    return _app
