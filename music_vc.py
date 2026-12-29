"""Group VC music: /play /skip /stop /queue /autoplay + assistant auto-join."""
import asyncio, io, os, random, re, time, html
import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CommandHandler, CallbackQueryHandler, ChatMemberHandler, ApplicationHandlerStop

M = None                      # main module
S = {}                        # chat_id -> state
A = {"client": None, "call": None, "me": None, "hooked": None, "lock": None}
GROUPS = ("group", "supergroup")
LANGS = {"bhojpuri": ("bhojpuri", "bhojpuriya", "khesari", "pawan singh", "lagelu", "bhatar", "shilpi raj", "neelkamal", "ritesh pandey"), "haryanvi": ("haryanvi",),
         "punjabi": ("punjabi", "sidhu", "diljit", "karan aujla"), "tamil": ("tamil",), "telugu": ("telugu",),
         "bengali": ("bengali", "bangla"), "english": ("english",), "hindi": ("hindi", "bollywood", "arijit", "jubin", "shreya ghoshal", "atif aslam", "neha kakkar", "kishore", "lata")}


MOODS = {"sad": ("sad", "dard", "bewafa", "judai", "broken"), "old": ("old", "purana", "purane", "90s", "kishore", "rafi", "lata"),
         "romantic": ("romantic", "love", "pyar"), "dj": ("dj", "remix", "party"), "bhakti": ("bhakti", "bhajan", "aarti", "chalisa"),
         "new": ("new", "latest", "naya")}
ICONS = {"bhojpuri": "🌾", "haryanvi": "🐂", "punjabi": "🦁", "hindi": "🎬", "sad": "💔", "old": "📻",
         "romantic": "💞", "dj": "🔊", "bhakti": "🙏", "new": "✨"}
SINGERS = {"bhojpuri": ("khesari lal", "pawan singh", "shilpi raj", "neelkamal singh", "ritesh pandey"),
           "hindi": ("arijit singh", "jubin nautiyal", "shreya ghoshal", "atif aslam", "neha kakkar"),
           "punjabi": ("karan aujla", "diljit dosanjh", "ap dhillon", "guru randhawa"),
           "haryanvi": ("renuka panwar", "sumit goswami", "masoom sharma")}
OLD_SINGERS = ("kishore kumar", "mohammed rafi", "lata mangeshkar", "kumar sanu", "udit narayan")
VOLUME = max(1, min(200, int(os.getenv("MUSIC_VOLUME", "160") or 160)))
CACHE, LOADING, FOUND, JOINED, MAIN_IN = {}, {}, {}, {}, {}   # speed ke liye
ADMINS, VOTES = {}, {}
VOTES_NEEDED = max(1, int(os.getenv("MUSIC_VOTES", "5") or 5))
IST = 19800


# ── riteshyt API (YouTube ka "Sign in to confirm you're not a bot" block isse bypass hota hai) ──
# Key MUST come from env (RITESH_API_KEY). Hardcoded keys removed for security + future-proofing.
YT_API = os.getenv("RITESH_API", "https://api.riteshyt.in").strip().rstrip("/")
YT_KEY = os.getenv("RITESH_API_KEY", "").strip()


def _secs(v):
    """213 / "3:33" / "1:02:03" -> seconds."""
    try:
        n = 0
        for part in str(v).split(":"): n = n * 60 + int(part)
        return n
    except ValueError: return 0


async def api_search(q, limit=10):
    if not YT_KEY: return []
    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=True) as h:
            for attempt in (1, 2):              # network jhatka => ek baar dobara
                try:
                    r = await h.get(f"{YT_API}/search", params={"q": q, "limit": limit, "api_key": YT_KEY})
                    break
                except httpx.TransportError:
                    if attempt == 2: raise
        r.raise_for_status()
        out = []
        for x in r.json().get("result") or []:
            if not x.get("id"): continue
            ch, th = x.get("channel"), x.get("thumbnails") or []
            out.append({"id": x["id"], "title": x.get("title"), "duration": _secs(x.get("duration")),
                        "url": x.get("link") or f"https://youtu.be/{x['id']}",
                        "channel": ch.get("name") if isinstance(ch, dict) else ch,
                        "thumb": th[0].get("url") if th else None})
        return out
    except Exception as e:                       # URL me key hoti hai, isliye sirf error ka naam
        print(f"[MUSIC-VC] api search: {type(e).__name__}")
        return []


async def api_download(t):
    """API se audio/video file temp me. Fail ho to exception."""
    import tempfile
    video = bool(t.get("video"))
    vid = t["id"] if re.fullmatch(r"[A-Za-z0-9_-]{11}", t["id"]) else ""
    params = {"query": vid or t["url"] or t["title"], "dl_type": "video" if video else "audio", "api_key": YT_KEY}
    if video: params["quality"] = int(os.getenv("VPLAY_HEIGHT", "720"))
    fd, path = tempfile.mkstemp(prefix="yt_", suffix=".mp4" if video else ".mp3")
    os.close(fd)
    ok, size = False, 0
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, read=120), follow_redirects=True) as h:
            async with h.stream("GET", f"{YT_API}/download", params=params) as r:
                if r.status_code != 200: raise RuntimeError(f"API HTTP {r.status_code}")
                kind = r.headers.get("content-type", "")
                if "json" in kind or "text/" in kind: raise RuntimeError("API ne file nahi di")
                with open(path, "wb") as f:
                    async for chunk in r.aiter_bytes(262144):
                        size += len(chunk)
                        if size > 300 * 1024 * 1024: raise RuntimeError("Video 300MB se badi hai")
                        f.write(chunk)
        if size < 10240: raise RuntimeError("API se khali file mili")
        ok = True
        return path
    except httpx.HTTPError as e:
        raise RuntimeError(f"API {type(e).__name__}") from None
    finally:
        if not ok and os.path.exists(path): os.remove(path)


class Banned(Exception): pass
class NoLink(Exception): pass


def _saved_autoplay(cid):
    """Pichli baar jo autoplay ON/OFF set tha (DB me persist — restart/redeploy ke baad bhi yaad rahega)."""
    try:
        return bool(M.DB.get("group_settings", {}).get(str(cid), {}).get("music_autoplay", False))
    except Exception:
        return False


def _save_autoplay(cid, on):
    try:
        M.DB.setdefault("group_settings", {}).setdefault(str(cid), {})["music_autoplay"] = bool(on)
        M.save_db()
    except Exception:
        pass


def song_key(title):
    """Same gaana alag upload-title se dobara na baje."""
    x = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", str(title).lower())
    x = re.split(r"[|:]", x)[0]
    x = re.sub(r"\b(official|video|audio|song|full|hd|4k|lyrical|lyrics|new|latest)\b|20\d\d", " ", x)
    return re.sub(r"[\W_]+", "", x)[:40] or str(title).lower()[:40]


def _saved(cid, key):
    try: return list(M.DB.get("group_settings", {}).get(str(cid), {}).get(key, []))
    except Exception: return []


def _store(cid, key, value):
    try:
        M.DB.setdefault("group_settings", {}).setdefault(str(cid), {})[key] = value
        M.save_db()
    except Exception as e:
        print(f"[MUSIC-VC] save: {type(e).__name__}")


def learn_taste(cid, s, t):
    """User ne khud jo gaana manga, uska mood/bhasha/singer yaad rakho."""
    s["lang"], s["mood"] = t.get("lang") or s["lang"], t.get("mood", "")
    artist = t.get("artist") or ""
    if "annie" in artist.lower() or artist == "Music": artist = ""
    s["taste"] = (s["taste"] + [{"lang": s["lang"], "artist": artist[:40]}])[-12:]
    s["next"] = None
    _store(cid, "music_taste", s["taste"])


def st(cid):
    if cid in S: return S[cid]
    taste = _saved(cid, "music_taste")
    return S.setdefault(cid, {"q": [], "cur": None, "auto": _saved_autoplay(cid), "lang": (taste[-1]["lang"] if taste else "hindi"), "hist": _saved(cid, "music_hist"), "count": 0,
                              "taste": taste, "loader": None,
                              "gen": 0, "lock": asyncio.Lock(), "msg": None, "bot": None, "paused": False,
                              "muted": False, "mood": "", "vol": VOLUME, "start": 0, "elapsed": 0, "tick": None, "next": None})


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
            fresh = A["client"] is not c or not c.is_connected()
            if not c.is_connected(): await c.connect()
            if fresh and not await c.is_user_authorized():
                A["client"] = None
                raise RuntimeError("String session expire ho gaya, naya banao")
            if fresh: A["me"] = None
            A["client"] = c
            if A["call"] is None:
                M._ensure_ffmpeg()
                PyTgCalls, _ = M._vc_import()
                if PyTgCalls is None: raise RuntimeError("py-tgcalls load nahi hua")
                call = PyTgCalls(c); await call.start(); A["call"] = call
        else:
            clients = M._ub_all_clients()
            if not clients: raise RuntimeError("String session add nahi hua. Owner ASSISTANT_SESSION set kare.")
            if A["client"] is None or not A["client"].is_connected(): A["client"], A["me"] = clients[0][1], None
            A["call"] = await M._vc_ensure(A["client"])
        if A["hooked"] is not A["call"]:
            A["call"].on_update()(on_stream_update)
            A["hooked"] = A["call"]
        A["me"] = A["me"] or await A["client"].get_me()
    return A["client"], A["call"]


async def call_do(names, *args):
    for n in names:
        fn = getattr(A["call"], n, None)
        if fn: return await fn(*args)
    raise RuntimeError("py-tgcalls method nahi mila")


async def ensure_joined(bot, chat):
    c, _ = await assistant()
    if time.time() - JOINED.get(chat.id, 0) < 300: return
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
    JOINED[chat.id] = time.time()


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


def detect_mood(text):
    low = (text or "").lower()
    return next((k for k, words in MOODS.items() if any(re.search(rf"\b{w}\b", low) for w in words)), "")


def claim(msg):
    now = time.time()
    for k in [k for k, t in _SEEN.items() if now - t > 120]: _SEEN.pop(k, None)
    key = (msg.chat_id, msg.message_id)
    if key in _SEEN: return False
    _SEEN[key] = now
    return True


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
    """Fast search: cache + 3.5s timeout, warna gaane ke naam se seedha download."""
    key = q.lower().strip()
    hit = FOUND.get(key)
    if hit and time.time() - hit[0] < 1800: return [track(x, by) for x in hit[1]]
    res = await api_search(q)
    if res:
        if len(FOUND) > 200: FOUND.clear()
        FOUND[key] = (time.time(), res)
        return [track(x, by) for x in res]
    try: data = await asyncio.wait_for(M.fetch_music_search(q, 10), 3.5)
    except asyncio.TimeoutError: data = {}
    if not isinstance(data, dict): data = {}
    res = [x for x in (data.get("results") or data.get("data") or []) if isinstance(x, dict)]
    if res:
        if len(FOUND) > 200: FOUND.clear()
        FOUND[key] = (time.time(), res)
        return [track(x, by) for x in res]
    if getattr(M, "MUSIC_KEYS", None):
        return [track({"id": f"annie:{q}", "title": q, "channel": "AnnieMusic 🎵", "url": q}, by)]
    return []


def in_use(path):
    return any(t and t.get("path") == path for s in S.values() for t in [s["cur"], *s["q"]])


def _video_file(t):
    """yt-dlp se video (default 720p HD). VPLAY_HEIGHT=480 se halka."""
    import yt_dlp, tempfile
    h = int(os.getenv("VPLAY_HEIGHT", "720"))
    vid = t["id"]
    src = f"https://youtu.be/{vid}" if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else f"ytsearch1:{t['title']}"
    opts = {"format": f"bv*[height<={h}]+ba/b[height<={h}]/b", "merge_output_format": "mp4", "noplaylist": True,
            "quiet": True, "outtmpl": os.path.join(tempfile.gettempdir(), "v_%(id)s.%(ext)s"),
            "max_filesize": 300 * 1024 * 1024}
    if os.getenv("YT_COOKIES"): opts["cookiefile"] = os.getenv("YT_COOKIES")
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(src, download=True)
        if "entries" in info: info = info["entries"][0]
        path = info["requested_downloads"][0]["filepath"]
    t["dur"] = t["dur"] or int(info.get("duration") or 0)
    return path


async def _fetch(key, t):
    try:
        path, why = None, "API key nahi hai"
        if YT_KEY:
            for attempt in (1, 2):
                try:
                    path = await asyncio.wait_for(api_download(t), 240); break
                except Exception as e:
                    why = str(e) if isinstance(e, RuntimeError) else type(e).__name__
                    print(f"[MUSIC-VC] api download try {attempt}: {why}")
        if not path:                              # backup raasta
            try:
                if t.get("video"): path = await asyncio.wait_for(asyncio.to_thread(_video_file, t), 240)
                else: path = (await M.music_fetch_file(t["id"], query_hint=t.get("url") or t["title"]))[0]
            except Exception as e:
                print(f"[MUSIC-VC] backup: {type(e).__name__}")
                raise RuntimeError(f"Download fail ({why}). Thodi der baad try karo.") from None
        CACHE[key] = path
        for k in list(CACHE)[:-15]:                       # sirf 15 gaane disk par
            if not in_use(CACHE[k]):
                try: os.remove(CACHE[k])
                except OSError: pass
                CACHE.pop(k, None)
        return path
    finally:
        LOADING.pop(key, None)


async def download(t):
    """Same gaana dobara = turant (cache). Ek gaana do baar download nahi hota."""
    key = ("v:" if t.get("video") else "") + (t.get("url") or t["id"] or t["title"])
    path = CACHE.get(key)
    if not (path and os.path.exists(path)):
        task = LOADING.get(key)
        if not task: task = LOADING[key] = asyncio.create_task(_fetch(key, t))
        path = await asyncio.shield(task)
    t["path"] = path
    return path


async def autoplay_pick(s):
    lang, mood = s["lang"], s["mood"]
    singers = OLD_SINGERS if mood == "old" and lang == "hindi" else SINGERS.get(lang, ("",))
    kind = mood or random.choice(("new", "hit", "superhit"))
    year = time.strftime("%Y")
    # pehle wo singer jo is group ne khud sune hain
    liked = list({x["artist"] for x in s["taste"] if x.get("artist") and x.get("lang") == lang})
    random.shuffle(liked)
    queries = [f"{a} {kind} song" for a in liked[:2]]
    rest = [f"{lang} {kind} song {n}".strip() for n in singers] + [f"{lang} {kind} song {year}", f"{lang} {kind} gana"]
    random.shuffle(rest)
    heard = set(s["hist"])
    for q in (queries + rest)[:6]:
        try: res = await search(q, "Autoplay")
        except Exception as e:
            print(f"[MUSIC-VC] autoplay search: {type(e).__name__}"); continue
        found = [t for t in res if not t["id"].startswith("annie:") and t["dur"] < 600
                 and not (0 < t["dur"] < 90) and song_key(t["title"]) not in heard
                 and not re.search(r"jukebox|nonstop|non stop|playlist|mashup", t["title"].lower())]
        if found:
            t = random.choice(found[:6]); t.update(lang=lang, mood=mood); return t
    if getattr(M, "MUSIC_KEYS", None):          # search API band ho to bhi autoplay na ruke
        q = random.choice(rest)
        return track({"id": f"annie:{q}", "title": q, "channel": "AnnieMusic 🎵", "url": q}, "Autoplay") | {"lang": lang, "mood": mood}
    return None


def cleanup(t):
    if t: t["path"] = None              # file cache me rehti hai (15 tak)


# ── now playing card ──
async def card(t):
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
    raw = None
    if t["thumb"]:
        try:
            async with httpx.AsyncClient(timeout=6, follow_redirects=True) as h:
                raw = (await h.get(t["thumb"])).content
        except Exception: pass

    def draw():
        try: art = Image.open(io.BytesIO(raw)).convert("RGB")
        except Exception: art = Image.new("RGB", (800, 800), (90, 40, 140))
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


def caption(s):
    t = s["cur"]
    title = html.escape(t["title"][:70])
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", t["id"]): title = f'<a href="https://youtu.be/{t["id"]}">{title}</a>'
    tags = [x for x in (s["lang"], s["mood"]) if x]
    mood = " • ".join(f"{ICONS.get(x, '🎶')} {x.upper()}" for x in tags)
    head = "⏸ ᴘᴀᴜsᴇᴅ" if s["paused"] else "➲ sᴛᴀʀᴛᴇᴅ sᴛʀᴇᴀᴍɪɴɢ"
    return (f"<b>{head} |</b>\n\n"
            f"<blockquote>❍ <b>ᴛɪᴛʟᴇ :</b> {title}\n"
            f"❍ <b>ᴅᴜʀᴀᴛɪᴏɴ :</b> {clock(t['dur']) + ' ᴍɪɴᴜᴛᴇs' if t['dur'] else 'ʟɪᴠᴇ'}\n"
            f"❍ <b>ʀᴇǫᴜᴇsᴛᴇᴅ ʙʏ :</b> {t.get('by_html') or html.escape(t['by'][:40])}\n"
            f"❍ <b>ᴍᴏᴏᴅ :</b> {mood}</blockquote>\n"
            f"<blockquote>⚡ <b>ᴍᴀᴅᴇ ʙʏ :</b> {html.escape(M.DEVELOPER)}</blockquote>")


def btn(text, key, style):
    try: return InlineKeyboardButton(text, callback_data=f"mp:{key}", api_kwargs={"style": style})
    except TypeError: return InlineKeyboardButton(text, callback_data=f"mp:{key}")


def buttons(s):
    dur = s["cur"]["dur"] if s["cur"] else 0
    pos = min(position(s), dur) if dur else position(s)
    n = int(10 * pos / dur) if dur else 5
    bar = f"{clock(pos)} {'━' * n}♬{'─' * (10 - n)} {clock(dur) if dur else 'LIVE'}"
    return InlineKeyboardMarkup([
        [btn(bar, "time", "primary")],
        [btn("▷", "resume", "success"), btn("II", "pause", "primary"), btn("↻", "replay", "primary"),
         btn("⏭", "skip", "primary"), btn("▢", "stop", "danger")],
        [btn(f"🔁 ᴀᴜᴛᴏᴘʟᴀʏ : {'ᴏɴ ✅' if s['auto'] else 'ᴏғғ ❌'}", "auto", "success" if s["auto"] else "danger")],
        [btn("✘ ᴄʟᴏsᴇ ✘", "close", "danger")]])


async def refresh_card(cid, full=True):
    s = st(cid)
    if s["msg"] and s["cur"]:
        try:
            if not full: await s["msg"].edit_reply_markup(reply_markup=buttons(s))
            elif s["msg"].photo: await s["msg"].edit_caption(caption(s), parse_mode="HTML", reply_markup=buttons(s))
            else: await s["msg"].edit_text(caption(s), parse_mode="HTML", reply_markup=buttons(s))
        except Exception: pass


async def ticker(cid, gen):
    s = st(cid)
    while s["gen"] == gen and s["cur"]:
        await asyncio.sleep(15)
        if s["gen"] != gen or s["paused"] or not s["cur"]: continue
        dur = s["cur"]["dur"]
        if dur and position(s) > dur + 8:          # stream-end event miss ho jaye to
            asyncio.create_task(advance(cid, gen)); return
        await refresh_card(cid, full=False)


# ── raat 12 baje (IST) safai ──
def remember(bot, msg):
    """Music ke message turant delete nahi hote; raat 12 baje ek saath."""
    if msg:
        M.DB.setdefault("music_msgs", []).append([bot.id, msg.chat_id, msg.message_id])
        M._save_soon(10)


async def purge():
    items = M.DB.get("music_msgs", [])
    M.DB["music_msgs"] = []; M._save_soon(2)
    live = {s["msg"].message_id for s in S.values() if s["msg"] and s["cur"]}
    for bid, cid, mid in items:
        if mid in live:
            M.DB["music_msgs"].append([bid, cid, mid]); continue
        bot = M._bot_by_id(bid)
        if bot and bot.id == bid:
            try: await bot.delete_message(cid, mid)
            except Exception: pass
            await asyncio.sleep(0.05)


async def midnight_loop():
    while True:
        await asyncio.sleep(86400 - (time.time() + IST) % 86400 + 1)
        try: await purge()
        except Exception as e: print(f"[MUSIC-VC] purge: {e}")


async def drop_card(s):
    """Purana card group me rehta hai, sirf uske buttons hatte hain."""
    if s["msg"]:
        msg, s["msg"] = s["msg"], None
        try: await msg.edit_reply_markup(reply_markup=None)
        except Exception: pass


async def send_card(s, cid):
    t, bot = s["cur"], s["bot"]
    for photo in (t["thumb"], "card"):                    # thumbnail URL sabse fast
        if not photo: continue
        try:
            if photo == "card": photo = await card(t)
            s["msg"] = await bot.send_photo(cid, photo, caption=caption(s), parse_mode="HTML", reply_markup=buttons(s))
            break
        except Exception as e: print(f"[MUSIC-VC] card: {e}")
    else:
        try: s["msg"] = await bot.send_message(cid, caption(s), parse_mode="HTML", reply_markup=buttons(s))
        except Exception: pass
    remember(bot, s["msg"])


async def stream(cid, path, video=False):
    """VC me bajao. MEDIUM quality = kam CPU, atakta/dheere nahi; volume tez."""
    _, call = await assistant()
    from pytgcalls.types import MediaStream
    kw = {} if video else {"video_flags": MediaStream.Flags.IGNORE}
    if video:
        from pytgcalls.types import VideoQuality
        kw["video_parameters"] = VideoQuality.SD_480p if os.getenv("VPLAY_HEIGHT") == "480" else VideoQuality.HD_720p
    try:
        from pytgcalls.types import AudioQuality
        kw["audio_parameters"] = AudioQuality.MEDIUM
    except ImportError: pass
    await call.play(cid, MediaStream(path, **kw))
    try: await call_do(("resume", "resume_stream"), cid)
    except Exception: pass
    try: await call_do(("change_volume_call",), cid, st(cid)["vol"])
    except Exception as e: print(f"[MUSIC-VC] volume: {type(e).__name__}")


async def prefetch(s):
    try:
        if s["q"]:
            await download(s["q"][0])
        elif s["auto"] and not s["next"]:
            gen, t = s["gen"], await autoplay_pick(s)
            if t and gen == s["gen"]:
                await download(t)
                if gen == s["gen"]: s["next"] = t
    except Exception as e: print(f"[MUSIC-VC] prefetch: {type(e).__name__}: {e}")


async def next_track(s):
    """Queue -> pehle se tayyar autoplay gaana -> naya autoplay. Download bhi yahin."""
    t = s["q"].pop(0) if s["q"] else None
    if not t and s["auto"]:
        ready, s["next"] = s["next"], None
        t = ready if ready and ready.get("lang") == s["lang"] else await autoplay_pick(s)
    if not t: return None, None
    try: return t, await download(t)
    except asyncio.CancelledError: raise
    except Exception as e:
        e.track = t
        raise


def vc_blocked(e):
    """VC band hai ya assistant ke paas permission nahi: agla gaana try karna bekaar."""
    name, text = type(e).__name__, str(e).lower()
    return ("GroupCall" in name or "ChatAdminRequired" in name or "admin privileges" in text
            or "chat_admin_required" in text or "groupcall_forbidden" in text)


async def advance(cid, gen=None):
    """Agla gaana. gen mismatch = purana event, ignore."""
    s = st(cid)
    async with s["lock"]:
        if gen is not None and gen != s["gen"]: return
        s["gen"] += 1; mine = s["gen"]
        old, s["cur"] = s["cur"], None
        cleanup(old); await drop_card(s)
        if old:                                     # skip par purana gaana turant roko
            try: await call_do(("pause", "pause_stream"), cid)
            except Exception: pass
        for _ in range(4):                          # kharab gaana ho to agla
            t = None
            try:
                loader = s["loader"] = asyncio.create_task(next_track(s))
                await asyncio.wait({loader})
                if s["loader"] is loader: s["loader"] = None
                if mine != s["gen"]: return
                if loader.cancelled(): continue     # loading ke beech skip dabaya
                t, path = loader.result()
                if not t: break
                if not t["dur"]: t["dur"] = int(await M._vc_duration(path, 0) or 0)
                await stream(cid, path, t.get("video", False))
                if mine != s["gen"]:                # beech me /stop aa gaya
                    await leave(cid); cleanup(t); return
            except Exception as e:
                t = t or getattr(e, "track", None)
                cleanup(t)
                print(f"[MUSIC-VC] play: {type(e).__name__}: {e}")
                if vc_blocked(e):
                    s["q"].clear(); s["next"] = None
                    await say(s, cid, "🎙 <b>Voice Chat me nahi aa paya.</b>\n1) Group me Voice Chat start karo\n"
                                      "2) Assistant ko admin banao (Manage Video Chats)\nPhir /play likho.")
                    break
                await say(s, cid, f"❌ Play nahi hua: {html.escape(str(e)[:100] or type(e).__name__)}")
                continue
            s.update(cur=t, start=time.time(), elapsed=0, paused=False, muted=False, count=s["count"] + 1)
            s["hist"] = (s["hist"] + [song_key(t["title"])])[-150:]
            _store(cid, "music_hist", s["hist"])
            if t["by"] == "Autoplay": s["lang"] = t.get("lang") or s["lang"]
            await send_card(s, cid)
            s["tick"] = asyncio.create_task(ticker(cid, mine))
            asyncio.create_task(prefetch(s))
            return
        await leave(cid)                            # queue khatam => turant VC se bahar
        if s["bot"]:
            try: remember(s["bot"], await s["bot"].send_message(cid, ended_text(), parse_mode="HTML"))
            except Exception: pass


async def say(s, cid, text):
    """Message bhejne me network error aaye to bhi player na atke."""
    try: await s["bot"].send_message(cid, text, parse_mode="HTML")
    except Exception as e: print(f"[MUSIC-VC] send: {type(e).__name__}")


def cancel_loading(s):
    t = s.get("loader")
    if t and not t.done():
        t.cancel(); return True
    return False


async def leave(cid):
    if A["call"]:
        try: await call_do(("leave_call", "leave_group_call"), cid)
        except Exception: pass


async def stop(cid):
    s = st(cid)
    s["gen"] += 1
    cancel_loading(s); s["next"] = None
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
        s["auto"] = not s["auto"]; _save_autoplay(cid, s["auto"]); await refresh_card(cid)
        return f"🔁 Autoplay {'ON' if s['auto'] else 'OFF'}"
    if key == "queue":
        rows = [f"{i}. {t['title'][:35]}" for i, t in enumerate(s["q"][:5], 1)]
        now = f"▶️ {s['cur']['title'][:35]}\n" if s["cur"] else ""
        return (now + "\n".join(rows)) or "Queue khali hai"
    if not s["cur"]:
        if s["loader"] and key == "skip":
            cancel_loading(s); return "⏭ Skip"
        if s["loader"] and key == "stop":
            await stop(cid); return "⏹ Band kar diya"
        return "Abhi kuch nahi baj raha"
    if key == "skip":
        await advance(cid, s["gen"]); return "⏭ Skip"
    if key == "stop":
        await stop(cid); return "⏹ Band kar diya"
    if key == "replay":
        await stream(cid, await download(s["cur"]), s["cur"].get("video", False))
        s.update(start=time.time(), elapsed=0, paused=False)
        await refresh_card(cid); return "↻ Dobara shuru"
    if key in ("pause", "resume"):
        if (key == "resume") != s["paused"]: return "👍 Pehle se hi aisa hai"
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


# ── naam, cards, admin, voting ──
def mention(user, message=None):
    if message is not None and getattr(message, "sender_chat", None) and message.sender_chat.id == message.chat_id:
        return "ᴀɴᴏɴʏᴍᴏᴜs ᴀᴅᴍɪɴ"
    return f'<a href="tg://user?id={user.id}">{html.escape((user.first_name or "User")[:40])}</a>'


def queue_card(t, pos):
    title = html.escape(t["title"][:70])
    return (f"<b>➲ ᴀᴅᴅᴇᴅ ᴛᴏ ǫᴜᴇᴜᴇ ᴀᴛ #{pos}</b>\n\n"
            f"<blockquote>≛ <b>ᴛɪᴛʟᴇ :</b> {title}\n"
            f"≛ <b>ᴅᴜʀᴀᴛɪᴏɴ :</b> {clock(t['dur']) + ' ᴍɪɴᴜᴛᴇs' if t['dur'] else 'ʟɪᴠᴇ'}\n"
            f"≛ <b>ʀᴇǫᴜᴇsᴛᴇᴅ ʙʏ :</b> {t.get('by_html') or html.escape(t['by'][:40])}</blockquote>")


def queue_buttons():
    return InlineKeyboardMarkup([
        [btn("▷", "resume", "success"), btn("II", "pause", "primary"), btn("⏭", "skip", "primary"), btn("▢", "stop", "danger")],
        [btn("✘ ᴄʟᴏsᴇ ✘", "close", "danger")]])


def ended_text(by="", word="ᴇɴᴅᴇᴅ/sᴛᴏᴩᴩᴇᴅ"):
    return f"⌦ <b>sᴛʀᴇᴀᴍ {word}</b> ♪" + (f"\n│\n└❐ <b>ʙʏ :</b> {by} ♫." if by else "")


async def is_admin(bot, chat_id, user_id, message=None):
    if message is not None and getattr(message, "sender_chat", None) and message.sender_chat.id == chat_id:
        return True                                   # anonymous admin
    if user_id in M.ADMIN_IDS: return True
    at, ids = ADMINS.get(chat_id, (0, set()))
    if time.time() - at > 600:
        try:
            ids = {m.user.id for m in await bot.get_chat_administrators(chat_id)}
            ADMINS[chat_id] = (time.time(), ids)
        except Exception as e:
            print(f"[MUSIC-VC] admins: {type(e).__name__}"); return False
    return user_id in ids


def vote_text():
    return ("<b>ᴀᴅᴍɪɴ ʀɪɢʜᴛs ɴᴇᴇᴅᴇᴅ</b>\n\nʀᴇғʀᴇsʜ ᴀᴅᴍɪɴ ᴄᴀᴄʜᴇ ᴠɪᴀ : /reload\n\n"
            f"» {VOTES_NEEDED} ᴠᴏᴛᴇs ɴᴇᴇᴅᴇᴅ ғᴏʀ ᴘᴇʀғᴏʀᴍɪɴɢ ᴛʜɪs ᴀᴄᴛɪᴏɴ.")


def vote_kb(key, count=0):
    label = "ᴠᴏᴛᴇ" + (f"  {count}/{VOTES_NEEDED}" if count else "")
    return InlineKeyboardMarkup([[btn(label, f"vote:{key}", "primary")]])


async def ask_vote(bot, cid, key):
    s = st(cid)
    v = VOTES.get((cid, key))
    if v and v["gen"] == s["gen"] and time.time() - v["at"] < 180: return    # pehle se chal raha
    VOTES[(cid, key)] = {"users": set(), "gen": s["gen"], "at": time.time()}
    remember(bot, await bot.send_message(cid, vote_text(), parse_mode="HTML", reply_markup=vote_kb(key)))


async def perform(bot, cid, key, by):
    """Skip/stop ka message group me; baaki ka chhota text return."""
    s = st(cid)
    if not s["cur"] and not s["loader"] and key not in ("auto", "queue"): return "Abhi kuch nahi baj raha"
    if key in ("skip", "stop"):
        VOTES.pop((cid, key), None)
        word = "sᴋɪᴩᴩᴇᴅ" if key == "skip" else "ᴇɴᴅᴇᴅ/sᴛᴏᴩᴩᴇᴅ"
        remember(bot, await bot.send_message(cid, ended_text(by, word), parse_mode="HTML"))
        if key == "skip":
            if not cancel_loading(s): await advance(cid, s["gen"])
        else: await stop(cid)
        return ""
    return await control(cid, key)


# ── commands ──
async def cmd_play(update, context):
    msg, chat, user = update.effective_message, update.effective_chat, update.effective_user
    bot, q = context.bot, " ".join(context.args or []).strip()
    video = msg.text.split()[0][1:].split("@")[0].lower() == "vplay"
    # send_message (reply nahi): koi dusra bot command delete kar de tab bhi chalega
    if not q: await bot.send_message(chat.id, "🎵 Use: /play gaane ka naam"); return
    who = mention(user, msg)
    note = await bot.send_message(chat.id, f"𝐌𝐮𝐬𝐢𝐜 𝐋𝐨𝐚𝐝𝐢𝐧𝐠 𝐅𝐨𝐫 ♡ {who}", parse_mode="HTML")
    s = st(chat.id)
    lang, mood = detect_lang(q, ""), detect_mood(q)

    async def find():
        found = await search(q, user.first_name or "User")
        if found:
            t = found[0]
            t["video"] = video
            t["by_html"] = who
            t["lang"] = lang or detect_lang(t["title"], s["lang"])
            t["mood"] = mood or detect_mood(t["title"])
            asyncio.create_task(download(t)).add_done_callback(lambda x: x.cancelled() or x.exception())
        return found

    # join, search aur download ek saath => jaldi
    joined, found = await asyncio.gather(ensure_joined(bot, chat), find(), return_exceptions=True)
    err = next((x for x in (joined, found) if isinstance(x, BaseException)), None)
    if isinstance(err, (Banned, NoLink)):
        text, kb = join_error(err)
        await note.edit_text(text, parse_mode="HTML", reply_markup=kb); return
    if err:
        await note.edit_text(f"❌ {str(err)[:150] or type(err).__name__}"); return
    if not found:
        await note.edit_text("❌ <b>Ye gaana nahi mila.</b>\nNaam ke saath singer bhi likho.", parse_mode="HTML"); return
    s["bot"] = bot
    if len(s["q"]) >= 30: await note.edit_text("📜 Queue full hai (30)."); return
    s["q"].append(found[0])
    learn_taste(chat.id, s, found[0])
    if s["cur"] or s["lock"].locked():
        await note.edit_text(queue_card(found[0], len(s["q"])), parse_mode="HTML", reply_markup=queue_buttons())
        remember(bot, note)
        await refresh_card(chat.id, full=False); return
    await advance(chat.id)
    try: await note.delete()
    except Exception: pass


async def cmd_volume(update, context):
    chat = update.effective_chat
    if not await is_admin(context.bot, chat.id, update.effective_user.id, update.effective_message):
        await context.bot.send_message(chat.id, "❌ Ye sirf group admin kar sakte hain"); return
    s = st(chat.id)
    try: s["vol"] = max(1, min(200, int(context.args[0])))
    except (IndexError, ValueError):
        await context.bot.send_message(chat.id, f"🔊 Volume: {s['vol']}\nUse: /volume 1-200"); return
    if s["cur"]:
        try: await call_do(("change_volume_call",), chat.id, s["vol"])
        except Exception:
            await context.bot.send_message(chat.id, "❌ Assistant ko 'Manage Video Chats' permission do"); return
    await context.bot.send_message(chat.id, f"🔊 Volume {s['vol']}")


HELP = ("🎵 <b>ᴍᴜsɪᴄ ᴄᴏᴍᴍᴀɴᴅs</b>\n\n"
        "<blockquote>/play naam — gaana bajao\n/vplay naam — HD video chalao\n/skip /next — agla gaana\n/pause /resume — roko / chalao\n"
        "/stop /end — band karo\n/queue — line dekho\n/autoplay — apne aap agla\n/volume 1-200 — awaaz\n"
        "/vcmute /vcunmute — mute\n/refresh — atak jaye to\n/reload — admin list refresh</blockquote>\n"
        "💡 Example: <code>/play bhojpuri sad song</code>")


async def cmd_musicmenu(update, context):
    await context.bot.send_message(update.effective_chat.id, HELP, parse_mode="HTML")
    raise ApplicationHandlerStop


async def cmd_control(update, context):
    msg, cid, bot = update.effective_message, update.effective_chat.id, context.bot
    name = msg.text.split()[0][1:].split("@")[0].lower()
    key = {"skip": "skip", "next": "skip", "stop": "stop", "end": "stop", "pause": "pause", "resume": "resume",
           "vcmute": "mute", "vcunmute": "mute", "autoplay": "auto", "queue": "queue"}[name]
    s = st(cid); s["bot"] = s["bot"] or bot
    if key != "queue" and not await is_admin(bot, cid, update.effective_user.id, msg):
        if key in ("skip", "stop", "pause", "resume") and (s["cur"] or s["loader"]): await ask_vote(bot, cid, key)
        else: await bot.send_message(cid, "❌ Ye sirf group admin kar sakte hain")
        return
    if (name == "vcmute" and s["muted"]) or (name == "vcunmute" and not s["muted"]):
        await bot.send_message(cid, "👍 Pehle se hi aisa hai"); return
    try:
        text = await perform(bot, cid, key, mention(update.effective_user, msg))
        if text: await bot.send_message(cid, text)
    except Exception as e: await bot.send_message(cid, f"❌ {str(e)[:120]}")


async def cmd_reload(update, context):
    chat, msg = update.effective_chat, update.effective_message
    ADMINS.pop(chat.id, None)
    await is_admin(context.bot, chat.id, update.effective_user.id, msg)
    await context.bot.send_message(chat.id, "✅ ᴀᴅᴍɪɴ ᴄᴀᴄʜᴇ ʀᴇғʀᴇsʜᴇᴅ")


async def cmd_refresh(update, context):
    chat = update.effective_chat
    if not await is_admin(context.bot, chat.id, update.effective_user.id, update.effective_message): return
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
    if key == "help":
        await q.answer(); await context.bot.send_message(chat.id, HELP, parse_mode="HTML")
        raise ApplicationHandlerStop
    if key == "time":
        await q.answer(); return
    bot, uid = context.bot, q.from_user.id
    admin = key == "queue" or await is_admin(bot, chat.id, uid)
    if key.startswith("vote:"):
        key = key[5:]
        v = VOTES.get((chat.id, key))
        if not v or v["gen"] != st(chat.id)["gen"] or time.time() - v["at"] > 180:
            await q.answer("Ye voting khatam ho chuki hai", show_alert=True); raise ApplicationHandlerStop
        if not admin:
            if uid in v["users"]:
                await q.answer("Aapka vote pehle hi lag chuka hai", show_alert=True); raise ApplicationHandlerStop
            v["users"].add(uid)
            if len(v["users"]) < VOTES_NEEDED:
                await q.answer("✅ Vote lag gaya")
                try: await q.edit_message_reply_markup(reply_markup=vote_kb(key, len(v["users"])))
                except Exception: pass
                raise ApplicationHandlerStop
        VOTES.pop((chat.id, key), None)
        await q.answer("✅ Ho raha hai")
        try: await q.message.delete()
        except Exception: pass
        await perform(bot, chat.id, key, mention(q.from_user) if admin else "ᴠᴏᴛɪɴɢ")
        raise ApplicationHandlerStop
    if not admin:
        if key in ("skip", "stop", "pause", "resume") and st(chat.id)["cur"]:
            await q.answer("Admin nahi ho, voting shuru"); await ask_vote(bot, chat.id, key)
        else:
            await q.answer("ᴀᴅᴍɪɴ ʀɪɢʜᴛs ɴᴇᴇᴅᴇᴅ", show_alert=True)
        raise ApplicationHandlerStop
    try:
        if key == "close":
            await q.answer(); await q.message.delete(); return
        if key in ("unban", "join"):
            await assistant()
            if key == "unban":
                await context.bot.unban_chat_member(chat.id, A["me"].id, only_if_banned=True)
            await ensure_joined(context.bot, await context.bot.get_chat(chat.id))
            await q.answer("✅ Ho gaya"); await q.edit_message_text("✅ Assistant group me aa gaya. Ab /play karo."); return
        s = st(chat.id); s["bot"] = s["bot"] or context.bot
        if key in ("skip", "stop"):
            await q.answer(); await perform(bot, chat.id, key, mention(q.from_user)); return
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


async def should_answer(bot, chat_id):
    """Group me main bot ho to sirf wahi bajaye; clone chup. Jo bot baja raha hai wahi controls le."""
    main = (M.MAIN_APP.get("app") or None)
    main = main.bot if main else None
    if main and bot.id != main.id:
        at, inside = MAIN_IN.get(chat_id, (0, False))
        if time.time() - at > 60:
            try:
                m = await main.get_chat_member(chat_id, main.id)
                inside = str(m.status) not in ("left", "kicked")
            except Exception: inside = False
            MAIN_IN[chat_id] = (time.time(), inside)
        if inside: return False
    s = st(chat_id)
    if s["cur"] and s["bot"] and s["bot"].id != bot.id and not (main and bot.id == main.id): return False
    return True


def only_group(fn):
    async def run(update, context):
        if not update.effective_message or update.effective_chat.type not in GROUPS or not update.effective_user: return
        # /stop: music na baj raha ho to purana tag-stop chalne do
        if update.effective_message.text.lower().startswith("/stop") and not (st(update.effective_chat.id)["cur"] or st(update.effective_chat.id)["loader"]): return
        if await should_answer(context.bot, update.effective_chat.id) and claim(update.effective_message):
            await fn(update, context)
        raise ApplicationHandlerStop
    return run


def setup(app, main_module):
    global M
    M = main_module
    for names, fn in ((["play", "vplay"], cmd_play), (["refresh"], cmd_refresh), (["volume"], cmd_volume), (["reload"], cmd_reload),
                      (["skip", "next", "stop", "end", "pause", "resume", "vcmute", "vcunmute", "autoplay", "queue"], cmd_control)):
        app.add_handler(CommandHandler(names, only_group(fn)), group=-7)
    app.add_handler(CommandHandler(["musicmenu", "mhelp"], cmd_musicmenu), group=-7)
    app.add_handler(CommandHandler(["restart", "reboot"], cmd_restart), group=-7)
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^mp:"), group=-7)
    app.add_handler(ChatMemberHandler(on_added, ChatMemberHandler.MY_CHAT_MEMBER), group=3)
