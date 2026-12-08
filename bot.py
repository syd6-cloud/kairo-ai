"""KairoAI Telegram adapter (long polling)."""
import os, sys, asyncio, logging, tempfile
BASE = os.environ.get("KAIRO_HOME") or os.path.dirname(os.path.abspath(__file__))   # data folder (default: this folder)

def load_env(path):
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1); os.environ.setdefault(k.strip(), v.strip().strip('"\''))

load_env(os.path.join(BASE, ".env"))
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("kairo")

missing = [k for k in ("TELEGRAM_BOT_TOKEN", "OWNER_ID") if not os.environ.get(k)]
if not (os.environ.get("XAI_API_KEY") or os.environ.get("GEMINI_API_KEY")): missing.append("XAI_API_KEY or GEMINI_API_KEY")
if missing:
    log.error("Missing %s in %s/.env – not starting. See README.md.", ", ".join(missing), BASE)
    sys.exit(0)   # clean exit: systemd won't restart-loop (Restart=on-failure)

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters
from core import Core, Reply
from llm import make_llm
import connectors

def make_tts():
    def tts(text, voice):
        import edge_tts
        out = tempfile.mktemp(suffix=".mp3", dir="/tmp")
        asyncio.run(asyncio.wait_for(edge_tts.Communicate(text, voice).save(out), timeout=20))   # never let TTS hang a reply
        return out
    return tts

vault = connectors.Vault(connectors.ensure_connector_key(os.path.join(BASE, ".env")))
llm, default_model, provider = make_llm(os.environ)
log.info("LLM provider: %s (default model %s)", provider, default_model)
core = Core(os.environ["OWNER_ID"], llm, tts=make_tts(), vault=vault, default_model=default_model)

async def send(update_or_chat, ctx, replies):
    own = update_or_chat if isinstance(update_or_chat, int) else update_or_chat.effective_chat.id
    for r in replies:
        chat_id = r.to or own
        if r.file_path:
            with open(r.file_path, "rb") as f:
                name = os.path.basename(r.file_path).split("-", 1)[-1]
                if r.file_path.endswith(".png"): await ctx.bot.send_photo(chat_id, f, caption=name)
                else: await ctx.bot.send_document(chat_id, f, filename=name)
            continue
        if r.voice_path:
            with open(r.voice_path, "rb") as f: await ctx.bot.send_audio(chat_id, f, title="KairoAI")
            os.remove(r.voice_path); continue
        kb = InlineKeyboardMarkup([[InlineKeyboardButton(l, callback_data=d) for l, d in r.buttons]]) if r.buttons else None
        text = r.text or "(empty)"
        for i in range(0, len(text), 4000):
            await ctx.bot.send_message(chat_id, text[i:i+4000], reply_markup=kb if i + 4000 >= len(text) else None,
                                       disable_web_page_preview=True)

def run_blocking(fn, *a): return asyncio.get_running_loop().run_in_executor(None, fn, *a)

async def traced(ctx, chat_id, fn, *a):
    """Run a core call with a live status message that is edited as tools/sources run; append a Sources list."""
    loop = asyncio.get_running_loop(); st = {"msg": None, "last": 0.0, "text": "", "busy": False}; futs = []
    async def show(text):
        try:
            if st["msg"] is None: st["msg"] = await ctx.bot.send_message(chat_id, text, disable_web_page_preview=True)
            elif text != st["text"]: await st["msg"].edit_text(text, disable_web_page_preview=True)
            st["text"] = text
        except Exception: pass
    def progress(msg, el):
        now = loop.time()
        if now - st["last"] < 1.2 and st["msg"] is not None: return       # Telegram edit rate limit
        st["last"] = now
        n = len(core.tl.sources or [])
        futs.append(asyncio.run_coroutine_threadsafe(show(f"{msg}\n⏱ {el:.0f}s" + (f" · {n} source(s)" if n else "")), loop))
    def work():
        core.begin_trace(progress)
        try: return fn(*a), core.take_sources(), core.elapsed()
        finally: core.end_trace()
    try: reps, src, el = await asyncio.wait_for(asyncio.shield(loop.run_in_executor(None, work)), timeout=60)
    except asyncio.TimeoutError:
        src = []
        reps, el = [Reply("⏱ Sorry – that's taking much longer than usual, so I stopped waiting. Please try again or ask a more specific question.")], 60.0
    for f in futs:
        try: await asyncio.wrap_future(f)
        except Exception: pass
    if st["msg"] is not None:
        await asyncio.sleep(0.3)
        try:
            if src: await st["msg"].edit_text(f"✅ Searched {len(src)} source(s) · {el:.0f}s")
            else: await st["msg"].delete()
        except Exception: pass
    if src:
        texts = [i for i, r in enumerate(reps) if r.text and not r.file_path and not r.voice_path]
        if texts: reps[texts[-1]].text += core.sources_text(src)
    return reps

async def admit(update: Update, ctx, invite=None):
    """Sign up unknown users per access mode (default OPEN: active immediately). Returns True if the update should be handled."""
    u = update.effective_user
    if core.is_owner(u.id) or core.user(u.id): return True
    name = " ".join(x for x in (u.first_name, u.last_name) if x) + (f" @{u.username}" if u.username else "")
    status, reps = await run_blocking(core.register, u.id, name, "telegram", invite)
    await send(update, ctx, reps)
    if status == "needs_invite":
        await update.effective_message.reply_text("KairoAI is invite-only right now. Send /start <invite code> to join."); return False
    if status == "pending":
        await update.effective_message.reply_text("Thanks! Your access request was sent. You'll get a message when it's approved."); return False
    return True

async def on_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    name = update.message.text.split()[0][1:].split("@")[0].lower()
    args = update.message.text.partition(" ")[2]
    if not await admit(update, ctx, args.strip() if name == "start" else None): return
    if name == "apps" and args.split()[:1] in (["connect"], ["mcp"], ["google"]) and core.allowed(update.effective_user.id):
        try: await update.message.delete()   # keep keys out of the chat history
        except Exception: pass
    await ctx.bot.send_chat_action(update.effective_chat.id, "typing")
    await send(update, ctx, await run_blocking(core.cmd, update.effective_user.id, name, args))

async def on_text(update: Update, ctx):
    if not await admit(update, ctx): return
    await ctx.bot.send_chat_action(update.effective_chat.id, "typing")
    await send(update, ctx, await traced(ctx, update.effective_chat.id, core.handle_text, update.effective_user.id, update.message.text))

async def on_media(update: Update, ctx):
    uid, m = update.effective_user.id, update.message
    if not await admit(update, ctx): return
    g = core.gate(uid, count=False)
    if g: return await send(update, ctx, [g])
    if m.photo: f, mime = m.photo[-1], "image/jpeg"
    elif m.voice: f, mime = m.voice, m.voice.mime_type or "audio/ogg"
    elif m.audio: f, mime = m.audio, m.audio.mime_type or "audio/mpeg"
    elif m.document: f, mime = m.document, m.document.mime_type or "application/octet-stream"
    if m.document and (m.document.file_name or "").lower().endswith((".heic", ".heif")): mime = "image/heic"
    if m.document and (m.document.file_name or "").lower().endswith(".csv"): mime = "text/csv"
    else: return
    if (f.file_size or 0) > 19_000_000: return await m.reply_text("That file is too big (max ~19 MB via Telegram bots).")
    if m.document and (m.document.file_name or "").lower().endswith(".docx"): mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    ok = mime.startswith(("image/", "audio/", "text/")) or mime in ("application/pdf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/vnd.ms-excel", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if not ok: return await m.reply_text(f"I can read photos, PDFs, text files and voice notes, not {mime} yet.")
    await ctx.bot.send_chat_action(update.effective_chat.id, "typing")
    data = bytes(await (await f.get_file()).download_as_bytearray())
    if mime.startswith("text/") and mime != "text/csv":
        reps = await run_blocking(core.handle_text, uid, (m.caption or "Summarise this file:") + "\n\n" + data.decode("utf-8", "ignore")[:30000])
    else:
        reps = await run_blocking(core.handle_media, uid, data, mime, m.caption or "")
    await send(update, ctx, reps)

async def on_location(update: Update, ctx):
    if not await admit(update, ctx): return
    loc = update.message.location
    await send(update, ctx, await run_blocking(core.handle_location, update.effective_user.id, loc.latitude, loc.longitude))

async def on_button(update: Update, ctx):
    q = update.callback_query; await q.answer()
    await q.edit_message_reply_markup(None)
    await send(update, ctx, await run_blocking(core.callback, update.effective_user.id, q.data))

async def ticker(app):
    """Every 30s: send due reminders."""
    while True:
        try:
            for uid, text in core.due_reminders():
                if uid > 0: await app.bot.send_message(uid, text)   # web users get it in their chat history
        except Exception as e: log.exception("ticker: %s", e)
        await asyncio.sleep(30)

async def post_init(app):
    app.create_task(ticker(app))
    try: await app.bot.send_message(core.owner_id, "KairoAI is online ✅ /help")
    except Exception as e: log.warning("could not greet owner: %s", e)

def main():
    app = Application.builder().token(os.environ["TELEGRAM_BOT_TOKEN"]).post_init(post_init).build()
    cmds = ["start", "help", "reset", "remember", "facts", "forget", "search", "tr", "voice", "voices", "model", "usage",
            "remind", "reminders", "cancel", "status", "restart", "logs", "backup", "apps", "access", "users", "approve", "deny", "ban", "unban", "invite", "cap", "places", "export", "learn", "kb", "rules", "reddit"]
    app.add_handler(CommandHandler(cmds, on_cmd))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.LOCATION, on_location))
    app.add_handler(MessageHandler(filters.PHOTO | filters.VOICE | filters.AUDIO | filters.Document.ALL, on_media))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(MessageHandler(filters.COMMAND, on_cmd))
    log.info("KairoAI polling; owner %s; access mode %s", core.owner_id, core.access_mode())
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)

if __name__ == "__main__": main()
