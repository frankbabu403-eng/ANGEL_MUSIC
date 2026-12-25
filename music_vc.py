"""Group VC music: /play /skip /stop /queue /autoplay + assistant auto-join."""
import asyncio, io, os, random, re, time, html
import httpx
from telegram import InlineKeyboardMarkup, InputMediaPhoto
from telegram.ext import CommandHandler, CallbackQueryHandler, ChatMemberHandler, ApplicationHandlerStop

M = None                      # main module
S = {}                        # chat_id -> state
A = {"client": None, "call": None, "me": None, "hooked": None, "lock": None}
GROUPS = ("group", "supergroup")
LANGS = {"bhojpuri": ("bhojpuri", "bhojpuriya", "khesari", "pawan singh"), "haryanvi": ("haryanvi",),
         "punjabi": ("punjabi", "sidhu", "diljit", "karan aujla"), "tamil": ("tamil",), "telugu": ("telugu",),
         "bengali": ("bengali", "bangla"), "english": ("english",), "hindi": ("hindi", "bollywood", "arijit")}


class Banned(Exception): pass
class NoLink(Exception): pass


def st(cid):
    return S.setdefault(cid, {"q": [], "cur": None, "auto": False, "lang": "hindi", "hist": [], "count": 0,
                              "gen": 0, "lock": asyncio.Lock(), "msg": None, "bot": None, "paused": False,
                              "muted": False, "start": 0, "elapsed": 0, "tick": None, "next": None})


async def assistant():
    """ASSISTANT_SESSION (env) ho to alag client, warna bot me login wala account."""
    A["lock"] = A["lock"] or asyncio.Lock()
    async with A["lock"]:
        raw = os.getenv("ASSISTANT_SESSION", "").strip()
        if raw:
            c = A["client"]
            if c is None:
                sess = M._norm_session(raw)
                if not sess: raise RuntimeError("ASSISTANT_SESSION galat hai")
                c = M._ub_client(sess)
                A["call"] = None
            if not c.is_connected(): await c.connect()
            if not await c.is_user_authorized():
                A["client"] = None
                raise RuntimeError("String session expire ho gaya, naya banao")
            A["client"] = c
            if A["call"] is None:
                M._ensure_ffmpeg()
                PyTgCalls, _ = M._vc_import()
                if PyTgCalls is None: raise RuntimeError("py-tgcalls load nahi hua")
                call = PyTgCalls(c); await call.start(); A["call"] = call
        else:
            clients = M._ub_all_clients()
            if not clients: raise RuntimeError("String session add nahi hua. Owner ASSISTANT_SESSION set kare.")
            if A["client"] is None or not A["client"].is_connected(): A["client"] = clients[0][1]
            A["call"] = await M._vc_ensure(A["client"])
        if A["hooked"] is not A["call"]:
            A["call"].on_update()(on_stream_update)
            A["hooked"] = A["call"]
        A["me"] = await A["client"].get_me()
    return A["client"], A["call"]


async def call_do(names, *args):
    for n in names:
        fn = getattr(A["call"], n, None)
        if fn: return await fn(*args)
    raise RuntimeError("py-tgcalls method nahi mila")


async def ensure_joined(bot, chat):
    c, _ = await assistant()
    try:
        m = await bot.get_chat_member(chat.id, A["me"].id)
        status = str(m.status)
        if status == "kicked" or (status == "restricted" and not getattr(m, "is_member", True)):
            raise Banned()
        inside = status != "left"
    except Banned: raise
    except Exception: inside = False
    if not inside:
        from telethon import functions, errors
        try:
            if chat.username:
                await c(functions.channels.JoinChannelRequest(chat.username))
            else:
                link = await bot.create_chat_invite_link(chat.id, member_limit=1)
                h = link.invite_link.rsplit("/", 1)[-1].lstrip("+")
                await c(functions.messages.ImportChatInviteRequest(h))
        except errors.UserAlreadyParticipantError: pass
        except Exception as e:
            print(f"[MUSIC-VC] join: {type(e).__name__}: {e}")
            raise NoLink()
    try: await c.get_input_entity(chat.id)
    except Exception: await c.get_dialogs(limit=200)


def join_error(e):
    if isinstance(e, Banned):
        return ("🚫 <b>Mera string session is group me ban hai.</b>\nNeeche button se unban karo "
                "(mujhe Ban Users permission chahiye)."), InlineKeyboardMarkup([[M.IKB("✅ Unban Assistant", callback_data="mp:unban")]])
    u = A["me"]
    who = f"@{u.username}" if u and u.username else (f"<code>{u.id}</code>" if u else "assistant")
    return (f"⚠️ <b>Mera string session add nahi hua hai.</b>\nMujhe admin banakar <b>Invite Users</b> permission do, "
            f"ya {who} ko khud add karo."), InlineKeyboardMarkup([[M.IKB("🔁 Add Karne Ki Koshish", callback_data="mp:join")]])


# ── songs ──
def detect_lang(text, old="hindi"):
    low = (text or "").lower()
    return next((k for k, words in LANGS.items() if any(w in low for w in words)), old)


_SEEN = {}     # (chat_id, msg_id) -> time : group me kai bot hon to command ek hi chalaye


def claim(msg):
    now = time.time()
    for k in [k for k, t in _SEEN.items() if now - t > 120]: _SEEN.pop(k, None)
    key = (msg.chat_id, msg.message_id)
    if key in _SEEN: return False
    _SEEN[key] = now
    return True


async def animate(note, q):
    """Dhoondhte waqt badalte styles."""
    frames = ("🔍 Dhoondh rahi hoon ▰▱▱▱", "🎧 Beat pakad rahi hoon ▰▰▱▱",
              "🎼 Sur mila rahi hoon ▰▰▰▱", "✨ Bas aa gaya ▰▰▰▰")
    i = 0
    while True:
        await asyncio.sleep(1.2)
        i += 1
        try: await note.edit_text(f"{frames[i % 4]}\n🎵 {q[:80]}")
        except Exception: pass


def track(item, by):
    vid = str(item.get("id") or item.get("video_id") or item.get("url") or "")
    thumb = item.get("thumb") or item.get("thumbnail")
    if not thumb and re.fullmatch(r"[A-Za-z0-9_-]{11}", vid): thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
    try: dur = int(item.get("duration") or 0)
    except (TypeError, ValueError): dur = 0
    return {"id": vid, "url": str(item.get("url") or ""), "title": str(item.get("title") or item.get("name") or "Song"), "dur": dur,
            "artist": str(item.get("channel") or item.get("artist") or "Music"),
            "thumb": thumb if isinstance(thumb, str) else None, "by": by, "path": None}


async def search(q, by):
    """API search + Annie direct-name fallback. Kabhi empty list mat chhodo agar key set hai."""
    data = await M.fetch_music_search(q, 10)
    if not isinstance(data, dict):
        data = {}
    res = data.get("results") or data.get("data") or []
    out = [track(x, by) for x in res if isinstance(x, dict)]
    if out:
        return out
    # Search list nahi mili — song name se seedha play (Annie /download url=NAME)
    if getattr(M, "MUSIC_API_KEY", None) or getattr(M, "MUSIC_KEYS", None):
        return [track({
            "id": f"annie:{q}",
            "title": q,
            "channel": "AnnieMusic 🎵",
            "duration": 0,
            "url": q,
            "source": "annie",
        }, by)]
    return []


async def download(t):
    if not (t["path"] and os.path.exists(t["path"])):
        t["path"] = (await M.music_fetch_file(t["id"], query_hint=t.get("url") or t["title"]))[0]
    return t["path"]


async def autoplay_pick(s):
    lang = s["lang"]
    queries = [f"new {lang} song", f"{lang} hit songs", f"{lang} romantic song", f"{lang} dj song",
               f"latest {lang} gana", f"{lang} superhit song"]
    random.shuffle(queries)
    for q in queries[:3]:
        found = [t for t in await search(q, "Autoplay 🔁") if t["title"].lower() not in s["hist"] and t["dur"] < 900]
        if found: return random.choice(found[:6])
    return None


def cleanup(t):
    if t and t.get("path"):
        try: os.remove(t["path"])
        except OSError: pass
        t["path"] = None


# ── now playing card ──
async def card(t):
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
    raw = None
    if t["thumb"]:
        try:
            async with httpx.AsyncClient(timeout=6, follow_redirects=True) as h:
                r = await h.get(t["thumb"])
                if r.status_code == 200: raw = r.content
        except Exception: pass

    def draw():
        nonlocal raw
        try: art = Image.open(io.BytesIO(raw)).convert("RGB")
        except Exception: raw, art = None, Image.new("RGB", (800, 800), (90, 40, 140))
        if raw:
            out = io.BytesIO(); ImageOps.fit(art, (1280, 720)).save(out, "JPEG", quality=90); out.seek(0)
            return out
        bg = ImageOps.fit(art, (1280, 720)).filter(ImageFilter.GaussianBlur(24)).point(lambda p: p * 0.45)
        cover = ImageOps.fit(art, (460, 460))
        mask = Image.new("L", (460, 460), 0)
        ImageDraw.Draw(mask).polygon([(80, 0), (460, 0), (460, 380), (380, 460), (0, 460), (0, 80)], fill=255)
        bg.paste(cover, (70, 130), mask)
        d = ImageDraw.Draw(bg)
        def font(n):
            name = "NotoSansDevanagari-Bold.ttf" if re.search("[\u0900-\u097f]", t["title"] + t["artist"]) else "DejaVuSans-Bold.ttf"
            try: return ImageFont.truetype(name, n)
            except OSError: return ImageFont.load_default(n)
        def clip(x, n): return x if len(x) <= n else x[:n - 1] + "…"
        d.text((590, 190), "NOW PLAYING", font=font(34), fill=(255, 90, 170))
        d.text((590, 270), clip(t["title"], 27), font=font(40), fill="white")
        d.text((590, 345), clip(t["artist"], 34), font=font(28), fill=(200, 200, 210))
        d.line((590, 440, 1200, 440), fill=(255, 90, 170), width=8)
        d.text((590, 470), clock(t["dur"]) if t["dur"] else "LIVE VC", font=font(28), fill="white")
        out = io.BytesIO(); bg.save(out, "JPEG", quality=85); out.seek(0)
        return out
    return await asyncio.to_thread(draw)


def clock(n):
    return f"{int(n) // 60}:{int(n) % 60:02d}"


def position(s):
    return s["elapsed"] + (0 if s["paused"] else time.time() - s["start"])


def progress_bar(pos, dur, width=16):
    """Colorful unicode progress bar — kitna baja, kitna baki."""
    if not dur or dur <= 0:
        return "🟣" + "・" * (width - 1)
    pct = max(0.0, min(1.0, pos / dur))
    filled = int(round(pct * width))
    # gradient-ish: filled = solid, tip = ball, rest = dots
    if filled <= 0:
        bar = "⚪" + "・" * (width - 1)
    elif filled >= width:
        bar = "🟢" * width
    else:
        bar = "🟢" * max(0, filled - 1) + "🔵" + "・" * (width - filled)
    return bar


def caption(s):
    t = s["cur"]
    title = html.escape(t["title"][:60])
    if t["url"].startswith("https://"):
        title = f'<a href="{html.escape(t["url"])}">{title}</a>'
    dur = f"{clock(t['dur'])} ᴍɪɴᴜᴛᴇs" if t["dur"] else "ʟɪᴠᴇ"
    return (
        "<b>➲ sᴛᴀʀᴛᴇᴅ sᴛʀᴇᴀᴍɪɴɢ |</b>\n"
        f"<blockquote>❍ <b>ᴛɪᴛʟᴇ :</b> {title}\n"
        f"❍ <b>ᴅᴜʀᴀᴛɪᴏɴ :</b> {dur}\n"
        f"❍ <b>ʀᴇǫᴜᴇsᴛᴇᴅ ʙʏ :</b> {html.escape(t['by'][:40])}</blockquote>\n"
        f"<blockquote>⚡ <b>ᴍᴀᴅᴇ ʙʏ :</b> {M.DEVELOPER}</blockquote>"
    )


def seek_bar(pos, dur, width=10):
    if not dur:
        return f"{clock(pos)} ─────♬ ʟɪᴠᴇ"
    n = int(round(max(0.0, min(1.0, pos / dur)) * width))
    return f"{clock(pos)} {'━' * n}♬{'─' * (width - n)} {clock(dur)}"


def buttons(s):
    b = lambda text, k, style: M.CBTN(text, callback_data=f"mp:{k}", style=style)
    dur = s["cur"]["dur"] if s["cur"] else 0
    pos = min(position(s), dur) if dur else position(s)
    return InlineKeyboardMarkup([
        [b(seek_bar(pos, dur), "noop", "primary")],
        [b("▷", "resume", "success"), b("II", "pause", "primary"), b("↻", "replay", "primary"),
         b("⏭", "skip", "primary"), b("▢", "stop", "danger")],
        [b(f"🔁 ᴀᴜᴛᴏᴘʟᴀʏ : {'ᴏɴ ✅' if s['auto'] else 'ᴏғғ ❌'}", "auto", "success")],
        [b("✘ ᴄʟᴏsᴇ ✘", "close", "danger")]])


async def refresh_card(cid):
    s = st(cid)
    if s["msg"] and s["cur"]:
        try: await s["msg"].edit_caption(caption(s), parse_mode="HTML", reply_markup=buttons(s))
        except Exception: pass


async def ticker(cid, gen):
    s = st(cid)
    while s["gen"] == gen and s["cur"]:
        await asyncio.sleep(12)
        if s["paused"]: continue
        dur = s["cur"]["dur"] if s["cur"] else 0
        if dur and position(s) > dur + 8:          # stream-end event miss ho jaye to
            asyncio.create_task(advance(cid, gen)); return
        await refresh_card(cid)


async def drop_card(s):
    if s["msg"]:
        try: await s["msg"].delete()
        except Exception: pass
        s["msg"] = None


async def prefetch(s):
    if s["q"]:
        try: await download(s["q"][0])
        except Exception as e: print(f"[MUSIC-VC] prefetch: {e}")


async def advance(cid, gen=None):
    """Agla gaana. gen mismatch = purana event, ignore."""
    s = st(cid)
    async with s["lock"]:
        if gen is not None and gen != s["gen"]: return
        s["gen"] += 1; mine = s["gen"]
        old, s["cur"] = s["cur"], None
        cleanup(old); await drop_card(s)
        for _ in range(4):                          # kharab gaana ho to agla
            t = s["q"].pop(0) if s["q"] else None
            try:
                if not t and s["auto"]: t = await autoplay_pick(s)
                if not t: break
                path = await download(t)
                if mine != s["gen"]: cleanup(t); return
                if not t["dur"]: t["dur"] = int(await M._vc_duration(path, 0) or 0)
                _, call = await assistant()
                from pytgcalls.types import MediaStream
                await call.play(cid, MediaStream(path, video_flags=MediaStream.Flags.IGNORE))
                if mine != s["gen"]:                # beech me /stop aa gaya
                    await leave(cid); cleanup(t); return
            except Exception as e:
                cleanup(t)
                print(f"[MUSIC-VC] play: {type(e).__name__}: {e}")
                if "GroupCall" in type(e).__name__:
                    s["q"].clear()
                    await s["bot"].send_message(cid, "🎙 Pehle group me Voice Chat start karo, phir /play likho.")
                    break
                await s["bot"].send_message(cid, f"❌ Play nahi hua: {html.escape(str(e)[:100] or type(e).__name__)}", parse_mode="HTML")
                continue
            s.update(cur=t, start=time.time(), elapsed=0, paused=False, muted=False, count=s["count"] + 1)
            s["hist"] = (s["hist"] + [t["title"].lower()])[-40:]
            try:
                s["msg"] = await s["bot"].send_photo(cid, await card(t), caption=caption(s), parse_mode="HTML", reply_markup=buttons(s))
            except Exception as e:
                print(f"[MUSIC-VC] card: {e}")
                try: s["msg"] = None; await s["bot"].send_message(cid, caption(s), parse_mode="HTML", reply_markup=buttons(s))
                except Exception: pass
            s["tick"] = asyncio.create_task(ticker(cid, mine))
            asyncio.create_task(prefetch(s))
            return
        await leave(cid)                            # queue khatam => turant VC se bahar


async def leave(cid):
    if A["call"]:
        try: await call_do(("leave_call", "leave_group_call"), cid)
        except Exception: pass


async def stop(cid):
    s = st(cid)
    s["gen"] += 1
    cleanup(s["cur"])
    for t in s["q"]: cleanup(t)
    s["q"].clear(); s["cur"] = None
    await drop_card(s)
    await leave(cid)


async def on_stream_update(*args):
    u = args[-1]
    name = type(u).__name__
    if name in ("StreamEnded", "StreamAudioEnded"):
        cid = u.chat_id; s = S.get(cid)
        if s and s["cur"] and time.time() - s["start"] > 3:
            asyncio.create_task(advance(cid, s["gen"]))


async def control(cid, key):
    """Return: user ko dikhane wala text."""
    s = st(cid)
    if key == "auto":
        s["auto"] = not s["auto"]; await refresh_card(cid)
        return f"🔁 Autoplay {'ON' if s['auto'] else 'OFF'}"
    if key == "queue":
        rows = [f"{i}. {t['title'][:35]}" for i, t in enumerate(s["q"][:5], 1)]
        now = f"▶️ {s['cur']['title'][:35]}\n" if s["cur"] else ""
        return (now + "\n".join(rows)) or "Queue khali hai"
    if not s["cur"]: return "Abhi kuch nahi baj raha"
    if key == "skip":
        await advance(cid, s["gen"]); return "⏭ Skip"
    if key == "stop":
        await stop(cid); return "⏹ Band kar diya"
    if key == "replay":
        from pytgcalls.types import MediaStream
        path = await download(s["cur"])
        s["start"] = time.time(); s["elapsed"] = 0; s["paused"] = False; s["muted"] = False
        await A["call"].play(cid, MediaStream(path, video_flags=MediaStream.Flags.IGNORE))
        await refresh_card(cid); return "↻ Dobara shuru"
    if key == "toggle":
        if s["paused"]:
            await call_do(("resume", "resume_stream"), cid); s["start"] = time.time(); s["paused"] = False
        else:
            await call_do(("pause", "pause_stream"), cid); s["elapsed"] = position(s); s["paused"] = True
        await refresh_card(cid); return "⏸ Paused" if s["paused"] else "▶️ Resumed"
    if key == "mute":
        await call_do(("unmute", "unmute_stream") if s["muted"] else ("mute", "mute_stream"), cid)
        s["muted"] = not s["muted"]; await refresh_card(cid)
        return "🔇 Muted" if s["muted"] else "🔊 Unmuted"
    return ""


# ── commands ──
async def cmd_play(update, context):
    msg, chat, user = update.effective_message, update.effective_chat, update.effective_user
    q = " ".join(context.args or []).strip()
    if not q: await msg.reply_text("🎵 Use: /play gaane ka naam"); return
    note = await msg.reply_text(f"🔍 Dhoondh rahi hoon ▰▱▱▱\n🎵 {q[:80]}")
    anim = asyncio.create_task(animate(note, q))
    try:                                    # join aur search ek saath => jaldi
        joined, found = await asyncio.gather(
            ensure_joined(context.bot, chat), search(q, user.first_name or "User"), return_exceptions=True)
    finally:
        anim.cancel()
        try: await anim
        except asyncio.CancelledError: pass
    err = next((x for x in (joined, found) if isinstance(x, BaseException)), None)
    if isinstance(err, (Banned, NoLink)):
        text, kb = join_error(err)
        await note.edit_text(text, parse_mode="HTML", reply_markup=kb); return
    if err:
        await note.edit_text(f"❌ {str(err)[:150] or type(err).__name__}"); return
    if not found:
        await note.edit_text(
            "❌ <b>Ye gaana nahi mila.</b>\n"
            "Naam ke saath singer bhi likho.\n"
            "Example: <code>/play Kesariya Arijit Singh</code>\n\n"
            "Agar phir bhi fail ho: env me <b>MUSIC_API_KEY</b> set karo "
            "(https://api.alonexraj.shop/account → Generate → restart)",
            parse_mode="HTML",
        )
        return
    try: await note.edit_text(f"✅ Mil gaya: {found[0]['title'][:80]}\n⏳ Load ho raha hai...")
    except Exception: pass
    s = st(chat.id); s["bot"] = context.bot
    s["lang"] = detect_lang(f"{q} {found[0]['title']}", s["lang"])
    if len(s["q"]) >= 30: await note.edit_text("📜 Queue full hai (30)."); return
    s["q"].append(found[0])
    if s["cur"] or s["lock"].locked():
        await note.edit_text(f"➕ Queue #{len(s['q'])}: {found[0]['title'][:80]}")
        await refresh_card(chat.id); return
    await advance(chat.id)
    try: await note.delete()
    except Exception: pass


async def skip(cid, name):
    s = st(cid)
    if not s["cur"]: return "Abhi kuch nahi baj raha"
    old, bot = s["cur"]["title"][:60], s["bot"]
    had_next = bool(s["q"]) or s["auto"]
    await bot.send_message(cid, f"⏭ {name[:30]} ne skip kiya: {old}\n"
                           + ("⏳ Agla gaana aa raha hai..." if had_next else "📭 Queue khali hai, VC se ja rahi hoon 👋"))
    await advance(cid, s["gen"])
    return ""


async def cmd_control(update, context):
    msg, cid = update.effective_message, update.effective_chat.id
    name = msg.text.split()[0][1:].split("@")[0].lower()
    key = {"skip": "skip", "next": "skip", "stop": "stop", "end": "stop", "pause": "toggle", "resume": "toggle",
           "vcmute": "mute", "vcunmute": "mute", "autoplay": "auto", "queue": "queue"}[name]
    s = st(cid); s["bot"] = context.bot
    if (name == "resume" and not s["paused"]) or (name == "pause" and s["paused"]) \
            or (name == "vcmute" and s["muted"]) or (name == "vcunmute" and not s["muted"]):
        await msg.reply_text("👍 Pehle se hi aisa hai"); return
    if key != "queue" and not await M._is_group_admin(context, update.effective_chat, update.effective_user.id):
        await msg.reply_text("❌ Ye sirf group admin kar sakte hain"); return
    try:
        text = await (skip(cid, update.effective_user.first_name or "Admin") if key == "skip" else control(cid, key))
        if text: await msg.reply_text(text)
    except Exception as e: await msg.reply_text(f"❌ {str(e)[:120]}")


async def cmd_refresh(update, context):
    chat = update.effective_chat
    if not await M._is_group_admin(context, chat, update.effective_user.id): return
    await stop(chat.id)
    S.pop(chat.id, None)
    try:
        await ensure_joined(context.bot, chat)
        await update.effective_message.reply_text("♻️ Refresh ho gaya. Ab /play karo.")
    except (Banned, NoLink) as e:
        text, kb = join_error(e)
        await update.effective_message.reply_text(text, parse_mode="HTML", reply_markup=kb)
    except Exception as e:
        await update.effective_message.reply_text(f"❌ {str(e)[:150]}")


async def cmd_restart(update, context):
    if update.effective_user.id not in M.ADMIN_IDS:
        await update.effective_message.reply_text("❌ Restart sirf bot owner kar sakta hai"); return
    await update.effective_message.reply_text("🔄 Bot restart ho raha hai, 10-30 second ruko...")
    for cid in list(S): await stop(cid)
    async def later():
        await asyncio.sleep(3)                      # update ack ho jaye, restart loop na bane
        if M._self_restart("owner /restart") is False:
            await update.effective_message.reply_text("⚠️ Restart limit (15 min me 5) ya AUTO_RESTART=0.")
    asyncio.create_task(later())


async def on_button(update, context):
    q = update.callback_query
    chat, key = q.message.chat, q.data[3:]
    if key == "noop":
        await q.answer(); return
    if key != "queue" and not await M._is_group_admin(context, chat, q.from_user.id):
        await q.answer("Sirf group admin", show_alert=True); return
    try:
        if key == "close":
            await q.answer(); await q.message.delete(); return
        if key in ("unban", "join"):
            await assistant()
            if key == "unban":
                await context.bot.unban_chat_member(chat.id, A["me"].id, only_if_banned=True)
            await ensure_joined(context.bot, await context.bot.get_chat(chat.id))
            await q.answer("✅ Ho gaya"); await q.edit_message_text("✅ Assistant group me aa gaya. Ab /play karo."); return
        s = st(chat.id); s["bot"] = context.bot
        if key == "skip":
            await q.answer("⏭ Skip"); await skip(chat.id, q.from_user.first_name or "Admin"); return
        if key in ("pause", "resume"):
            if (key == "pause") == s["paused"]:
                await q.answer("👍 Pehle se hi aisa hai"); return
            key = "toggle"
        await q.answer((await control(chat.id, key))[:190], show_alert=key == "queue")
    except Exception as e:
        print(f"[MUSIC-VC] button: {type(e).__name__}: {e}")
        try: await q.answer("❌ Nahi ho paya. Bot ki permissions check karo.", show_alert=True)
        except Exception: pass


async def on_added(update, context):
    cm = update.my_chat_member
    if cm.chat.type not in GROUPS: return
    if str(cm.old_chat_member.status) in ("member", "administrator") or str(cm.new_chat_member.status) not in ("member", "administrator"):
        if str(cm.new_chat_member.status) != "administrator": return
    try: await ensure_joined(context.bot, cm.chat)
    except Exception as e: print(f"[MUSIC-VC] auto-join: {type(e).__name__}")   # /play par user ko batayenge


def only_group(fn):
    async def run(update, context):
        if not update.effective_message or update.effective_chat.type not in GROUPS or not update.effective_user: return
        # /stop: music na baj raha ho to purana tag-stop chalne do
        if update.effective_message.text.lower().startswith("/stop") and not st(update.effective_chat.id)["cur"]: return
        if claim(update.effective_message): await fn(update, context)
        raise ApplicationHandlerStop
    return run


def setup(app, main_module):
    global M
    M = main_module
    for names, fn in ((["play"], cmd_play), (["refresh"], cmd_refresh),
                      (["skip", "next", "stop", "end", "pause", "resume", "vcmute", "vcunmute", "autoplay", "queue"], cmd_control)):
        app.add_handler(CommandHandler(names, only_group(fn)), group=-7)
    app.add_handler(CommandHandler(["restart", "reboot"], cmd_restart), group=-7)
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^mp:"), group=-7)
    app.add_handler(ChatMemberHandler(on_added, ChatMemberHandler.MY_CHAT_MEMBER), group=3)
