from __future__ import annotations

import logging

import httpx
from telegram import Bot, Update
from telegram.constants import ChatAction
from telegram.error import TelegramError
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from .config import Settings, load
from .context import ContextTooLong
from .friends import cmd_friends, cmd_rounds, friends_reply
from .providers import AllFailed, Router
from .store import Store
from .telegram_utils import chunks, serialized

log = logging.getLogger("bot")

HELP = (
    "Send me a message and I will reply.\n\n"
    "/models  list models\n"
    "/model <name|auto>  select a model\n"
    "/new  clear the conversation\n"
    "/status  model availability\n"
    "/friends [on|off|smart|all]  assistant team\n"
    "/rounds <1-3>  maximum contributions per friend\n"
    "/id  show your Telegram user ID"
)


def _d(ctx: ContextTypes.DEFAULT_TYPE):
    bd = ctx.application.bot_data
    return bd["s"], bd["st"], bd["router"]


def allowed(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> bool:
    u = update.effective_user
    return bool(u) and u.id in _d(ctx)[0].allowed


async def cmd_id(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"Your Telegram user ID: {update.effective_user.id}")


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        await update.message.reply_text("Access denied. Use /id and add your ID to ALLOWED_USER_IDS.")
        return
    await update.message.reply_text(HELP)


async def cmd_models(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        return
    s, st, _ = _d(ctx)
    cur = st.get_model(update.effective_chat.id) or "auto"
    lines = [f"{'▶' if cur == 'auto' else ' '} auto (automatic failover)"]
    for a, m in s.models.items():
        lines.append(f"{'▶' if a == cur else ' '} {a} [{m.provider}] {m.desc}")
    await update.message.reply_text("\n".join(lines) + "\n\n/model <name> or /model auto")


async def cmd_model(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        return
    s, st, _ = _d(ctx)
    chat = update.effective_chat.id
    if not ctx.args:
        await update.message.reply_text(f"Current model: {st.get_model(chat) or 'auto'}")
        return
    name = ctx.args[0]
    if name == "auto":
        st.set_model(chat, None)
    elif name in s.models:
        st.set_model(chat, name)
    else:
        await update.message.reply_text("Unknown model. See /models")
        return
    await update.message.reply_text(f"Model selected: {name}")


async def cmd_new(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        return
    _d(ctx)[1].clear(update.effective_chat.id)
    await update.message.reply_text("Conversation cleared.")


async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        return
    s, _, router = _d(ctx)
    lines = []
    for a in s.chain:
        r = router.remaining(a)
        lines.append(f"{a}: {'ok' if not r else f'paused for {r}s'}")
    await update.message.reply_text("\n".join(lines))


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        return
    s, st, router = _d(ctx)
    chat = update.effective_chat.id
    if s.friends and st.get_pref(chat, "friends") == "on":
        await friends_reply(update, ctx)
        return
    try:
        await ctx.bot.send_chat_action(chat, ChatAction.TYPING)
    except TelegramError:
        pass  # The typing indicator is optional.
    messages = ([{"role": "system", "content": s.system}]
                + st.history(chat, max(0, s.history - 1))
                + [{"role": "user", "content": update.message.text}])
    try:
        reply, used = await router.complete(messages, st.get_model(chat))
    except ContextTooLong as e:
        await update.message.reply_text(str(e))
        return
    except AllFailed as e:
        await update.message.reply_text(
            "No model completed the request. Please try again shortly.\n" + "\n".join(e.errors[:6])
        )
        return
    st.add_exchange(chat, update.message.text, reply)
    if s.show_model:
        reply += f"\n\n— {used}"
    for part in chunks(reply):
        await update.message.reply_text(part)


async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    # HTTP exception messages may contain URLs with tokens or prompt text.
    log.error("Error while processing an update: %s", type(ctx.error).__name__)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text("Internal error. Please try again shortly.")
        except TelegramError:
            pass


def build_application(s: Settings) -> Application:
    async def post_init(app: Application) -> None:
        store = Store(s.db_path, s.stored_messages)
        client = httpx.AsyncClient(timeout=httpx.Timeout(s.request_timeout, connect=10))
        fb = {}
        app.bot_data.update(s=s, st=store, router=Router(s, client), client=client, friend_bots=fb)
        for f in s.friends:
            if not f.token:
                continue
            b = None
            try:
                b = Bot(f.token)
                await b.initialize()  # Verify the token.
                fb[f.name] = b
            except Exception as e:  # noqa: BLE001
                log.warning("Invalid token for %s (%s): replies will use the main bot", f.name, type(e).__name__)
                if b is not None:
                    try:
                        await b.shutdown()
                    except TelegramError:
                        log.warning("Failed to shut down the bot for %s", f.name)
        log.info("Friends using their own bots: %s", ", ".join(fb) or "none")

    async def post_shutdown(app: Application) -> None:
        if "client" in app.bot_data:
            await app.bot_data["client"].aclose()
        for b in app.bot_data.get("friend_bots", {}).values():
            try:
                await b.shutdown()
            except TelegramError:
                log.warning("Failed to shut down a friend bot")
        if "st" in app.bot_data:
            app.bot_data["st"].close()

    app = (Application.builder().token(s.token).concurrent_updates(s.concurrent_chats)
           .post_init(post_init).post_shutdown(post_shutdown).build())
    for name, fn in [
        ("id", cmd_id), ("start", cmd_start), ("help", cmd_start), ("models", cmd_models),
        ("model", cmd_model), ("new", cmd_new), ("status", cmd_status),
        ("friends", cmd_friends), ("rounds", cmd_rounds),
        ("amici", cmd_friends), ("giri", cmd_rounds),  # Legacy command aliases.
    ]:
        app.add_handler(CommandHandler(name, serialized(fn)))
    app.add_handler(MessageHandler((filters.ChatType.PRIVATE | filters.ChatType.GROUPS) & filters.TEXT & ~filters.COMMAND, serialized(on_text)))
    app.add_error_handler(on_error)
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # HTTPX logs request URLs at INFO level, which exposes the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        s = load()
    except ValueError as e:
        raise SystemExit(f"Invalid configuration: {e}") from None
    log.info("Enabled models: %s", ", ".join(s.chain))
    if not s.allowed:
        log.warning("ALLOWED_USER_IDS is empty: AI access is disabled. Send /id to the bot.")
    build_application(s).run_polling(drop_pending_updates=False, allowed_updates=["message"])


if __name__ == "__main__":
    main()
