from __future__ import annotations

import logging

import httpx
from telegram import Bot, Update
from telegram.constants import ChatAction
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from .config import load
from .friends import cmd_amici, cmd_giri, friends_reply
from .providers import AllFailed, Router
from .store import Store

log = logging.getLogger("bot")

HELP = (
    "Scrivimi qualcosa e ti rispondo.\n\n"
    "/models  elenco modelli\n"
    "/model <nome|auto>  scegli il modello\n"
    "/new  azzera la conversazione\n"
    "/status  stato dei modelli\n"
    "/amici [on|off]  chat di gruppo con tutti i modelli come amici\n"
    "/giri <1-3>  giri di risposte degli amici\n"
    "/id  mostra il tuo ID Telegram"
)


def chunks(text: str, n: int = 4000):
    while text:
        if len(text) <= n:
            yield text
            return
        cut = text.rfind("\n", 0, n)
        cut = cut if cut > n // 2 else n
        yield text[:cut]
        text = text[cut:].lstrip("\n")


def _d(ctx: ContextTypes.DEFAULT_TYPE):
    bd = ctx.application.bot_data
    return bd["s"], bd["st"], bd["router"]


def allowed(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> bool:
    u = update.effective_user
    return bool(u) and u.id in _d(ctx)[0].allowed


async def cmd_id(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"Il tuo ID Telegram: {update.effective_user.id}")


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        await update.message.reply_text("Non autorizzato. Usa /id e aggiungi il tuo ID ad ALLOWED_USER_IDS.")
        return
    await update.message.reply_text(HELP)


async def cmd_models(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        return
    s, st, _ = _d(ctx)
    cur = st.get_model(update.effective_chat.id) or "auto"
    lines = [f"{'▶' if cur == 'auto' else ' '} auto (failover automatico)"]
    for a, m in s.models.items():
        lines.append(f"{'▶' if a == cur else ' '} {a} [{m.provider}] {m.desc}")
    await update.message.reply_text("\n".join(lines) + "\n\n/model <nome> oppure /model auto")


async def cmd_model(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        return
    s, st, _ = _d(ctx)
    chat = update.effective_chat.id
    if not ctx.args:
        await update.message.reply_text(f"Modello attuale: {st.get_model(chat) or 'auto'}")
        return
    name = ctx.args[0]
    if name == "auto":
        st.set_model(chat, None)
    elif name in s.models:
        st.set_model(chat, name)
    else:
        await update.message.reply_text("Modello sconosciuto. Vedi /models")
        return
    await update.message.reply_text(f"Ok, modello: {name}")


async def cmd_new(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        return
    _d(ctx)[1].clear(update.effective_chat.id)
    await update.message.reply_text("Conversazione azzerata.")


async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        return
    s, _, router = _d(ctx)
    lines = []
    for a in s.chain:
        r = router.remaining(a)
        lines.append(f"{a}: {'ok' if not r else f'in pausa {r}s'}")
    await update.message.reply_text("\n".join(lines))


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not allowed(update, ctx):
        return
    s, st, router = _d(ctx)
    chat = update.effective_chat.id
    if s.friends and st.get_pref(chat, "friends") == "on":
        await friends_reply(update, ctx)
        return
    st.add(chat, "user", update.message.text)
    await ctx.bot.send_chat_action(chat, ChatAction.TYPING)
    messages = [{"role": "system", "content": s.system}] + st.history(chat, s.history)
    try:
        reply, used = await router.complete(messages, st.get_model(chat))
    except AllFailed as e:
        st.drop_last(chat)
        await update.message.reply_text(
            "Tutti i modelli sono occupati o in pausa, riprova tra poco.\n" + "\n".join(e.errors[:6])
        )
        return
    except Exception:
        log.exception("errore inatteso")
        st.drop_last(chat)
        await update.message.reply_text("Errore interno, riprova.")
        return
    st.add(chat, "assistant", reply)
    if s.show_model:
        reply += f"\n\n— {used}"
    for part in chunks(reply):
        await update.message.reply_text(part)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx a INFO scrive gli URL, che contengono il token del bot
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = load()
    log.info("Modelli attivi: %s", ", ".join(s.chain))
    if not s.allowed:
        log.warning("ALLOWED_USER_IDS vuoto: nessuno potra' usare il bot. Scrivi /id al bot.")

    async def post_init(app: Application) -> None:
        client = httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10))
        fb = {}
        for f in s.friends:
            if not f.token:
                continue
            b = Bot(f.token)
            try:
                await b.initialize()  # verifica il token
                fb[f.name] = b
            except Exception as e:  # noqa: BLE001
                log.warning("Token di %s non valido (%s): parlera' tramite il bot principale", f.name, type(e).__name__)
        log.info("Amici con bot proprio: %s", ", ".join(fb) or "nessuno")
        app.bot_data.update(s=s, st=Store(s.db_path), router=Router(s, client), client=client, friend_bots=fb)

    async def post_shutdown(app: Application) -> None:
        await app.bot_data["client"].aclose()
        for b in app.bot_data.get("friend_bots", {}).values():
            await b.shutdown()

    app = Application.builder().token(s.token).post_init(post_init).post_shutdown(post_shutdown).build()
    for name, fn in [
        ("id", cmd_id), ("start", cmd_start), ("help", cmd_start), ("models", cmd_models),
        ("model", cmd_model), ("new", cmd_new), ("status", cmd_status),
        ("amici", cmd_amici), ("giri", cmd_giri),
    ]:
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(MessageHandler((filters.ChatType.PRIVATE | filters.ChatType.GROUPS) & filters.TEXT & ~filters.COMMAND, on_text))
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
