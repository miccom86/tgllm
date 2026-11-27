"""Modalita' amici: ogni modello e' un personaggio (con il suo bot Telegram) e tutti parlano nella stessa chat."""
from __future__ import annotations

import asyncio
import logging
import re

from telegram import Update
from telegram.constants import ChatAction
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from .context import ContextTooLong
from .providers import AllFailed
from .telegram_utils import chunks

log = logging.getLogger("friends")


def _d(ctx: ContextTypes.DEFAULT_TYPE):
    bd = ctx.application.bot_data
    return bd["s"], bd["st"], bd["router"]


def _bots(ctx: ContextTypes.DEFAULT_TYPE) -> dict:
    return ctx.application.bot_data.get("friend_bots", {})


def pick(text: str, friends: list) -> list:
    """Se scrivi @nome rispondono solo i chiamati, altrimenti tutti."""
    named = [f for f in friends if re.search(rf"@{re.escape(f.name)}(?!\w)", text, re.I)]
    return named or list(friends)


def system_prompt(f, friends: list, base: str) -> str:
    others = ", ".join(x.name for x in friends if x is not f) or "nessun altro"
    return (
        f"{base}\n\n"
        f"Sei {f.name}, uno degli amici in una chat di gruppo con l'utente e con {others}. "
        f"Carattere: {f.persona}\n"
        "Regole: scrivi solo il tuo messaggio, senza il tuo nome davanti; massimo 3-4 frasi; "
        "tono naturale da chat tra amici; commenta anche quello che hanno detto gli altri "
        "(puoi essere d'accordo o in disaccordo, chiamandoli per nome) senza ripetere cio' che e' gia' stato detto; "
        "rispondi nella lingua dell'utente."
    )


def transcript(f, history: list[tuple[str, str]], max_chars: int = 24000) -> str:
    prefix = "Conversazione finora:\n"
    suffix = f"\n\nOra tocca a {f.name}. Scrivi solo il messaggio di {f.name}."
    budget = max_chars - len(prefix) - len(suffix)
    lines = []
    for sp, txt in reversed(history):
        line = f"{sp}: {txt}"
        size = len(line) + (1 if lines else 0)
        if size > budget:
            break
        lines.append(line)
        budget -= size
    if not lines:
        raise ContextTooLong("Messaggio troppo lungo: accorcialo e riprova.")
    return prefix + "\n".join(reversed(lines)) + suffix


def clean(f, text: str) -> str:
    return re.sub(rf"^\s*[\*_]*{re.escape(f.name)}[\*_]*\s*:\s*", "", text, flags=re.I).strip()


async def _typing(ctx: ContextTypes.DEFAULT_TYPE, chat: int, f) -> None:
    b = _bots(ctx).get(f.name) or ctx.bot
    try:
        await b.send_chat_action(chat, ChatAction.TYPING)
    except TelegramError:
        pass


async def _say(ctx: ContextTypes.DEFAULT_TYPE, update: Update, f, text: str) -> None:
    """Scrive col bot dell'amico; se non ce l'ha (o non e' nel gruppo) usa il bot principale."""
    b = _bots(ctx).get(f.name)
    if b:
        try:
            for part in chunks(text):
                await b.send_message(update.effective_chat.id, part)
            return
        except TelegramError as e:
            log.warning("%s: invio col suo bot fallito (%s)", f.name, type(e).__name__)
    for part in chunks(f"{f.emoji} {f.name}: {text}"):
        await update.message.reply_text(part)


async def friends_reply(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    try:
        async with asyncio.timeout(_d(ctx)[0].friends_timeout):
            await _friends_reply(update, ctx)
    except TimeoutError:
        await update.message.reply_text("Tempo massimo degli amici raggiunto; puoi continuare con un nuovo messaggio.")


async def _friends_reply(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    s, st, router = _d(ctx)
    chat = update.effective_chat.id
    text = update.message.text
    cast = pick(text, s.friends)
    speaker = update.effective_user.full_name
    # Valida il messaggio prima di salvarlo per tutti gli amici chiamati.
    try:
        for f in cast:
            transcript(f, [(speaker, text)], s.history_chars - len(system_prompt(f, s.friends, s.system)))
    except ContextTooLong as e:
        await update.message.reply_text(str(e))
        return
    st.g_add(chat, speaker, text)
    rounds = int(st.get_pref(chat, "rounds") or s.friends_rounds)
    spoke = 0

    for rnd in range(rounds):
        for f in cast:
            await _typing(ctx, chat, f)
            system = system_prompt(f, s.friends, s.system)
            try:
                messages = [
                    {"role": "system", "content": system},
                    {"role": "user", "content": transcript(f, st.g_history(chat, s.history), s.history_chars - len(system))},
                ]
                # strict: se il modello dell'amico e' offline, l'amico salta il turno
                reply, _ = await router.complete(messages, f.model, strict=True)
            except AllFailed as e:
                if rnd == 0:
                    await update.message.reply_text(f"{f.emoji} {f.name} non risponde ({e.errors[0]})")
                continue
            except ContextTooLong:
                await update.message.reply_text(f"{f.emoji} {f.name}: contesto troppo lungo, usa /new.")
                continue
            reply = clean(f, reply)
            if not reply:
                continue
            st.g_add(chat, f.name, reply)
            spoke += 1
            await _say(ctx, update, f, reply)

    if not spoke:
        await update.message.reply_text("Nessun amico ha risposto, riprova tra poco.")


async def cmd_amici(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    s, st, _ = _d(ctx)
    if update.effective_user.id not in s.allowed:
        return
    chat = update.effective_chat.id
    if not s.friends:
        await update.message.reply_text("Nessun amico attivo: controlla friends.yaml e le chiavi API in keys.env.")
        return
    arg = ctx.args[0].lower() if ctx.args else ""
    if arg in ("on", "off"):
        st.set_pref(chat, "friends", arg)
    state = st.get_pref(chat, "friends") or "off"
    rounds = int(st.get_pref(chat, "rounds") or s.friends_rounds)
    own = _bots(ctx)
    roster = "\n".join(
        f"{f.emoji} {f.name} ({f.model}) {'[bot proprio]' if f.name in own else '[via bot principale]'}: {f.persona}"
        for f in s.friends
    )
    cost = len(s.friends) * rounds
    await update.message.reply_text(
        f"Modalita' amici: {state.upper()}\n\n{roster}\n\n"
        f"/amici on | off\n/giri <1-3>  quanti giri di risposte (ora {rounds})\n"
        f"@nome per chiamarne uno solo, es. @{s.friends[0].name} cosa ne pensi?\n\n"
        f"Attenzione: ogni tuo messaggio = fino a {cost} richieste API (quota gratuita!)."
    )


async def cmd_giri(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    s, st, _ = _d(ctx)
    if update.effective_user.id not in s.allowed:
        return
    chat = update.effective_chat.id
    if not ctx.args or not ctx.args[0].isdigit() or not 1 <= int(ctx.args[0]) <= 3:
        await update.message.reply_text("Uso: /giri 1, 2 o 3. Con piu' giri gli amici si rispondono tra loro.")
        return
    st.set_pref(chat, "rounds", ctx.args[0])
    await update.message.reply_text(f"Ok, {ctx.args[0]} giro/i di risposte.")
