"""Group VC music: /play /skip /stop /queue /autoplay + assistant auto-join.
Fixes (Dec 2026):
- Skip race-condition + loader cancel solid
- Autoplay: user's mind/mood/lang (Hindi/Bhojpuri/English/...) + new songs, no cross-lang jump
- Network retries on search/download/send
- Clear ChatAdminRequired / admin privileges message
- No random VC leave while queue/autoplay still has work
"""
import asyncio, io, os, random, re, time, html
import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CommandHandler, CallbackQueryHandler, ChatMemberHandler, ApplicationHandlerStop

M = None                      # main module
S = {}                        # chat_id -> state
A = {"client": None, "call": None, "me": None, "hooked": None, "lock": None}
GROUPS = ("group", "supergroup")
LANGS = {
    "bhojpuri": ("bhojpuri", "bhojpuriya", "khesari", "pawan singh", "lagelu", "bhatar", "shilpi raj", "neelkamal", "ritesh pandey"),
    "haryanvi": ("haryanvi",),
    "punjabi": ("punjabi", "sidhu", "diljit", "karan aujla"),
    "tamil": ("tamil",),
    "telugu": ("telugu",),
    "bengali": ("bengali", "bangla"),
    "english": ("english", "english song", "pop song", "ed sheeran", "taylor swift", "justin bieber", "ariana", "weeknd", "drake"),
    "hindi": ("hindi", "bollywood", "arijit", "jubin", "shreya ghoshal", "atif aslam", "neha kakkar", "kishore", "lata"),
}
MOODS = {
    "sad": ("sad", "dard", "bewafa", "judai", "broken", "gham", "rona"),
    "old": ("old", "purana", "purane", "90s", "kishore", "rafi", "lata"),
    "romantic": ("romantic", "love", "pyar", "ishq", "mohabbat"),
    "dj": ("dj", "remix", "party", "club"),
    "bhakti": ("bhakti", "bhajan", "aarti", "chalisa", "devotional"),
    "new": ("new", "latest", "naya", "2024", "2025", "2026"),
}
ICONS = {
    "bhojpuri": "🌾", "haryanvi": "🐂", "punjabi": "🦁", "hindi": "🎬", "english": "🌍",
    "sad": "💔", "old": "📻", "romantic": "💞", "dj": "🔊", "bhakti": "🙏", "new": "✨",
}
SINGERS = {
    "bhojpuri": ("khesari lal", "pawan singh", "shilpi raj", "neelkamal singh", "ritesh pandey"),
    "hindi": ("arijit singh", "jubin nautiyal", "shreya ghoshal", "atif aslam", "neha kakkar", "tulsi kumar", "jass manak"),
    "punjabi": ("karan aujla", "diljit dosanjh", "ap dhillon", "guru randhawa"),
    "haryanvi": ("renuka panwar", "sumit goswami", "masoom sharma"),
    "english": ("ed sheeran", "the weeknd", "ariana grande", "dua lipa", "justin bieber", "taylor swift"),
}
OLD_SINGERS = ("kishore kumar", "mohammed rafi", "lata mangeshkar", "kumar sanu", "udit narayan")
VOLUME = max(1, min(200, int(os.getenv("MUSIC_VOLUME", "160") or 160)))
CACHE, LOADING, FOUND, JOINED, MAIN_IN = {}, {}, {}, {}, {}
URLS = {}                     # direct link cache: key -> (time, url, headers, dur)
VC_TIMEOUT = int(os.getenv("VC_JOIN_TIMEOUT", "25") or 25)
DEAD_SESSION = set()          # assistant ki kharab session string (dobara try nahi)
DEAD_MSG = ("ASSISTANT_SESSION kharab ho chuki hai (do jagah se chali thi). "
            "Nayi string banao, env me badlo aur restart karo.")


class VCTimeout(Exception):
    pass
ADMINS, VOTES = {}, {}
API_DEAD = [0.0]             # download API 404 de to 10 min tak skip
_BG = set()


def bg(coro):
    """Button ko block kiye bina background kaam."""
    task = asyncio.create_task(coro)
    _BG.add(task)
    task.add_done_callback(lambda x: (_BG.discard(x), x.cancelled() or x.exception()))
    return task


VOTES_NEEDED = max(1, int(os.getenv("MUSIC_VOTES", "5") or 5))
IST = 19800

# Accept the historical and current deployment variable names. A common cause of
# "API key nahi hai" was setting MUSIC_API_KEY/RUHI_API_KEY while this module
# only read RITESH_API_KEY.
YT_API = (os.getenv("RITESH_API_URL") or os.getenv("RITESH_API") or
          os.getenv("MUSIC_API_URL") or os.getenv("PRIMARY_API_URL") or
          "https://api.riteshyt.in").strip().rstrip("/")
YT_KEY = next((os.getenv(k, "").strip() for k in (
    "MUSIC_API_KEY", "RITESH_API_KEY", "RUHI_API_KEY", "YT_API_KEY",
    "YOUTUBE_API_KEY", "ANNIE_API_KEY"
) if os.getenv(k, "").strip()), "")


def _secs(v):
    try:
        n = 0
        for part in str(v).split(":"):
            n = n * 60 + int(part)
        return n
    except ValueError:
        return 0


async def _http_get(url, params=None, timeout=8, attempts=3):
    """Network jhatke ke liye retry + short backoff."""
    last = None
    for i in range(attempts):
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as h:
                return await h.get(url, params=params or {})
        except (httpx.TransportError, httpx.TimeoutException, httpx.HTTPError) as e:
            last = e
            await asyncio.sleep(0.4 * (i + 1))
    if last:
        raise last
    raise RuntimeError("http get failed")


async def api_search(q, limit=10):
    if not YT_KEY:
        return []
    try:
        r = await _http_get(f"{YT_API}/search", {"q": q, "limit": limit, "api_key": YT_KEY}, timeout=3.5, attempts=2)
        r.raise_for_status()
        out = []
        for x in r.json().get("result") or []:
            if not x.get("id"):
                continue
            ch, th = x.get("channel"), x.get("thumbnails") or []
            out.append({
                "id": x["id"], "title": x.get("title"), "duration": _secs(x.get("duration")),
                "url": x.get("link") or f"https://youtu.be/{x['id']}",
                "channel": ch.get("name") if isinstance(ch, dict) else ch,
                "thumb": th[0].get("url") if th else None,
            })
        return out
    except Exception as e:
        print(f"[MUSIC-VC] api search: {type(e).__name__}")
        return []


async def api_download(t):
    import tempfile
    if time.time() < API_DEAD[0]:
        raise RuntimeError("API HTTP 404 (download endpoint not found)")
    video = bool(t.get("video"))
    vid = t["id"] if re.fullmatch(r"[A-Za-z0-9_-]{11}", t["id"]) else ""
    params = {"query": vid or t["url"] or t["title"], "dl_type": "video" if video else "audio", "api_key": YT_KEY}
    if video:
        params["quality"] = int(os.getenv("VPLAY_HEIGHT", "720"))
    fd, path = tempfile.mkstemp(prefix="yt_", suffix=".mp4" if video else ".mp3")
    os.close(fd)
    ok, last_err = False, "fail"
    try:
        for attempt in range(1, 4):
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(25, read=150), follow_redirects=True) as h:
                    async with h.stream("GET", f"{YT_API}/download", params=params) as r:
                        if r.status_code in (401, 403):
                            last_err = f"API key rejected (HTTP {r.status_code})"
                            break
                        if r.status_code == 404:
                            # A missing endpoint is not transient; do not waste three retry windows.
                            last_err = "API HTTP 404 (download endpoint not found)"
                            API_DEAD[0] = time.time() + 600
                            break
                        if r.status_code != 200:
                            raise RuntimeError(f"API HTTP {r.status_code}")
                        kind = r.headers.get("content-type", "")
                        if "json" in kind or "text/" in kind:
                            raise RuntimeError("API ne file nahi di")
                        size = 0
                        with open(path, "wb") as f:
                            async for chunk in r.aiter_bytes(262144):
                                size += len(chunk)
                                if size > 300 * 1024 * 1024:
                                    raise RuntimeError("File 300MB se badi hai")
                                f.write(chunk)
                if size < 10240:
                    raise RuntimeError("API se khali file mili")
                ok = True
                return path
            except (httpx.HTTPError, RuntimeError, OSError) as e:
                last_err = str(e) if isinstance(e, RuntimeError) else type(e).__name__
                print(f"[MUSIC-VC] api download try {attempt}: {last_err}")
                await asyncio.sleep(0.5 * attempt)
        raise RuntimeError(last_err)
    finally:
        # fail / timeout / cancel par adhuri file na bache
        if not ok and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


class Banned(Exception):
    pass


class NoLink(Exception):
    pass


def _saved_autoplay(cid):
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
    x = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", str(title).lower())
    x = re.split(r"[|:]", x)[0]
    x = re.sub(r"\b(official|video|audio|song|full|hd|4k|lyrical|lyrics|new|latest)\b|20\d\d", " ", x)
    return re.sub(r"[\W_]+", "", x)[:40] or str(title).lower()[:40]


def _saved(cid, key):
    try:
        return list(M.DB.get("group_settings", {}).get(str(cid), {}).get(key, []))
    except Exception:
        return []


def _store(cid, key, value):
    try:
        M.DB.setdefault("group_settings", {}).setdefault(str(cid), {})[key] = value
        M.save_db()
    except Exception as e:
        print(f"[MUSIC-VC] save: {type(e).__name__}")


def learn_taste(cid, s, t):
    """User ne jo gaana manga uska lang/mood/artist yaad — autoplay isi mind se chale."""
    s["lang"] = t.get("lang") or s["lang"] or "hindi"
    s["mood"] = t.get("mood") or s.get("mood") or ""
    artist = t.get("artist") or ""
    if "annie" in artist.lower() or artist == "Music":
        artist = ""
    entry = {"lang": s["lang"], "artist": artist[:40], "mood": s["mood"]}
    s["taste"] = (s.get("taste") or []) + [entry]
    s["taste"] = s["taste"][-16:]
    s["next"] = None
    _store(cid, "music_taste", s["taste"])


def st(cid):
    if cid in S:
        return S[cid]
    taste = _saved(cid, "music_taste")
    lang = (taste[-1]["lang"] if taste else "hindi")
    mood = (taste[-1].get("mood") if taste else "") or ""
    return S.setdefault(cid, {
        "q": [], "cur": None, "auto": _saved_autoplay(cid),
        "lang": lang, "hist": _saved(cid, "music_hist"), "count": 0,
        "taste": taste, "loader": None,
        "gen": 0, "lock": asyncio.Lock(), "msg": None, "bot": None, "paused": False,
        "muted": False, "mood": mood, "vol": VOLUME, "start": 0, "elapsed": 0,
        "tick": None, "next": None, "loop": False,
    })


async def assistant():
    A["lock"] = A["lock"] or asyncio.Lock()
    async with A["lock"]:
        raw = (os.getenv("ASSISTANT_SESSION") or os.getenv("STRING_SESSION") or "").strip()
        if raw:
            sess = M._norm_session(raw)
            if not sess:
                raise RuntimeError("ASSISTANT_SESSION galat hai")
            if sess in DEAD_SESSION:
                raise RuntimeError(DEAD_MSG)
            shared = M._ub_live_client(sess)          # userbot me yahi session ho to WAHI client use karo
            c = shared or A["client"]
            if shared is None and c is not None and A.get("borrowed"):
                c = None                              # udhaar ka client band ho chuka
            if c is None:
                if not M._ub_session_lock(sess):
                    raise RuntimeError("Assistant session dusre process me chal raha hai")
                c = M._ub_client(sess)
            if A["client"] is not c:
                A["call"] = None
            A["borrowed"] = shared is not None
            fresh = A["client"] is not c or not c.is_connected()
            if not c.is_connected():
                try:
                    await c.connect()
                except Exception as e:
                    if "duplicated" not in type(e).__name__.lower():
                        raise
                    DEAD_SESSION.add(sess)            # sirf assistant ruke; userbot chalta rahe
                    A.update(client=None, call=None, me=None)
                    raise RuntimeError(DEAD_MSG) from None
            if fresh and not await c.is_user_authorized():
                A["client"] = None
                raise RuntimeError("String session expire ho gaya, naya banao")
            if fresh:
                A["me"] = None
            A["client"] = c
            if A["call"] is None:                     # is client par PyTgCalls pehle se ho to wahi lo
                A["call"] = next((v.get("call") for v in M._VC_MAP.values() if v.get("client") is c), None)
            if A["call"] is None:
                M._ensure_ffmpeg()
                PyTgCalls, _ = M._vc_import()
                if PyTgCalls is None:
                    raise RuntimeError("py-tgcalls load nahi hua")
                call = PyTgCalls(c)
                await call.start()
                A["call"] = call
                if shared is not None:                # VC commands bhi yahi call object use karein
                    key = next((k for k, x in M._ub_all_clients() if x is c), "main")
                    M._VC_MAP.setdefault(key, {"idle": None, "tok": 0, "task": None}).update(call=call, MS=_, client=c)
        else:
            clients = M._ub_all_clients()
            if not clients:
                raise RuntimeError("String session add nahi hua. Owner ASSISTANT_SESSION set kare.")
            if A["client"] is None or not A["client"].is_connected():
                A["client"], A["me"] = clients[0][1], None
            A["call"] = await M._vc_ensure(A["client"])
        if A["hooked"] is not A["call"]:
            A["call"].on_update()(on_stream_update)
            A["hooked"] = A["call"]
        A["me"] = A["me"] or await A["client"].get_me()
    return A["client"], A["call"]


async def call_do(names, *args):
    for n in names:
        fn = getattr(A["call"], n, None)
        if fn:
            return await fn(*args)
    raise RuntimeError("py-tgcalls method nahi mila")


async def ensure_joined(bot, chat):
    c, _ = await assistant()
    if time.time() - JOINED.get(chat.id, 0) < 300:
        return
    try:
        m = await bot.get_chat_member(chat.id, A["me"].id)
        status = str(m.status)
        if status == "kicked" or (status == "restricted" and not getattr(m, "is_member", True)):
            raise Banned()
        inside = status != "left"
    except Banned:
        raise
    except Exception:
        inside = False
    if not inside:
        from telethon import functions, errors
        try:
            if chat.username:
                await c(functions.channels.JoinChannelRequest(chat.username))
            else:
                link = await bot.create_chat_invite_link(chat.id, member_limit=1)
                h = link.invite_link.rsplit("/", 1)[-1].lstrip("+")
                await c(functions.messages.ImportChatInviteRequest(h))
        except errors.UserAlreadyParticipantError:
            pass
        except Exception as e:
            print(f"[MUSIC-VC] join: {type(e).__name__}: {e}")
            raise NoLink()
    try:
        await c.get_input_entity(chat.id)
    except Exception:
        await c.get_dialogs(limit=200)
    JOINED[chat.id] = time.time()


def join_error(e):
    if isinstance(e, Banned):
        return (
            "🚫 <b>Mera string session is group me ban hai.</b>\nNeeche button se unban karo "
            "(mujhe Ban Users permission chahiye)."
        ), InlineKeyboardMarkup([[M.IKB("✅ Unban Assistant", callback_data="mp:unban")]])
    u = A["me"]
    who = f"@{u.username}" if u and u.username else (f"<code>{u.id}</code>" if u else "assistant")
    return (
        f"⚠️ <b>Mera string session add nahi hua hai.</b>\nMujhe admin banakar <b>Invite Users</b> permission do, "
        f"ya {who} ko khud add karo."
    ), InlineKeyboardMarkup([[M.IKB("🔁 Add Karne Ki Koshish", callback_data="mp:join")]])


def detect_lang(text, old="hindi"):
    low = (text or "").lower()
    return next((k for k, words in LANGS.items() if any(re.search(rf"\b{w}\b", low) for w in words)), old or "hindi")


_SEEN = {}


def detect_mood(text):
    low = (text or "").lower()
    return next((k for k, words in MOODS.items() if any(re.search(rf"\b{w}\b", low) for w in words)), "")


def claim(msg):
    now = time.time()
    for k in [k for k, t in _SEEN.items() if now - t > 120]:
        _SEEN.pop(k, None)
    key = (msg.chat_id, msg.message_id)
    if key in _SEEN:
        return False
    _SEEN[key] = now
    return True


def track(item, by):
    vid = str(item.get("id") or item.get("video_id") or item.get("url") or "")
    thumb = item.get("thumb") or item.get("thumbnail")
    if not thumb and re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
        thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
    try:
        dur = int(item.get("duration") or 0)
    except (TypeError, ValueError):
        dur = 0
    return {
        "id": vid, "url": str(item.get("url") or ""),
        "title": str(item.get("title") or item.get("name") or "Song"), "dur": dur,
        "artist": str(item.get("channel") or item.get("artist") or "Music"),
        "thumb": thumb if isinstance(thumb, str) else None, "by": by, "path": None,
    }


async def search(q, by):
    key = q.lower().strip()
    hit = FOUND.get(key)
    if hit and time.time() - hit[0] < 1800:
        return [track(x, by) for x in hit[1]]
    res = await api_search(q)
    if res:
        if len(FOUND) > 200:
            FOUND.clear()
        FOUND[key] = (time.time(), res)
        return [track(x, by) for x in res]
    try:
        data = await asyncio.wait_for(M.fetch_music_search(q, 10), 4.0)
    except (asyncio.TimeoutError, Exception):
        data = {}
    if not isinstance(data, dict):
        data = {}
    res = [x for x in (data.get("results") or data.get("data") or []) if isinstance(x, dict)]
    if res:
        if len(FOUND) > 200:
            FOUND.clear()
        FOUND[key] = (time.time(), res)
        return [track(x, by) for x in res]
    if getattr(M, "MUSIC_KEYS", None):
        return [track({"id": f"annie:{q}", "title": q, "channel": "AnnieMusic 🎵", "url": q}, by)]
    return []


def in_use(path):
    return any(t and t.get("path") == path for s in S.values() for t in [s["cur"], s.get("next"), *s["q"]])


def _video_file(t):
    import yt_dlp, tempfile
    h = int(os.getenv("VPLAY_HEIGHT", "720"))
    vid = t["id"]
    src = f"https://youtu.be/{vid}" if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else f"ytsearch1:{t['title']}"
    opts = {
        "format": f"bv*[height<={h}]+ba/b[height<={h}]/b", "merge_output_format": "mp4", "noplaylist": True,
        "quiet": True, "outtmpl": os.path.join(tempfile.gettempdir(), "v_%(id)s.%(ext)s"),
        "max_filesize": 300 * 1024 * 1024,
    }
    if os.getenv("YT_COOKIES"):
        opts["cookiefile"] = os.getenv("YT_COOKIES")
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(src, download=True)
        if "entries" in info:
            info = info["entries"][0]
        requested = info.get("requested_downloads") or []
        path = (requested[0].get("filepath") if requested else None) or info.get("filepath")
        if not path or not os.path.isfile(path):
            # yt-dlp may report the merged path only after prepare_filename().
            path = y.prepare_filename(info)
            stem, _ext = os.path.splitext(path)
            if not os.path.isfile(path) and os.path.isfile(stem + ".mp4"):
                path = stem + ".mp4"
        if not path or not os.path.isfile(path) or os.path.getsize(path) < 10240:
            raise RuntimeError("yt-dlp video file nahi bana saka")
    t["dur"] = t["dur"] or int(info.get("duration") or 0)
    return path


def _direct_url(t):
    """YouTube ka seedha audio link (poori file download ka wait nahi)."""
    import yt_dlp
    vid = t["id"]
    src = f"https://youtu.be/{vid}" if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else f"ytsearch1:{t['title']}"
    opts = {"format": "bestaudio/best", "noplaylist": True, "quiet": True, "no_warnings": True, "socket_timeout": 6}
    if os.getenv("YT_COOKIES"):
        opts["cookiefile"] = os.getenv("YT_COOKIES")
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(src, download=False)
    if "entries" in info:
        info = info["entries"][0]
    t["dur"] = t["dur"] or int(info.get("duration") or 0)
    t["headers"] = info.get("http_headers") or None
    return info["url"]


async def _first_audio(t):
    """Direct link aur API file dono saath; jo pehle mile wahi bajega."""
    tasks = [asyncio.create_task(asyncio.wait_for(asyncio.to_thread(_direct_url, t), 12))]
    if YT_KEY and time.time() >= API_DEAD[0]:
        tasks.append(asyncio.create_task(asyncio.wait_for(api_download(t), 240)))
    pending = set(tasks)
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for d in done:
                if not d.exception():
                    return d.result()
                print(f"[MUSIC-VC] source: {type(d.exception()).__name__}")
        return None
    finally:
        for p in pending:
            p.cancel()


async def _fetch(key, t):
    try:
        if not t.get("video") and not t.get("no_direct"):
            found = await _first_audio(t)
            if found and found.startswith("http"):
                if len(URLS) > 200:
                    URLS.clear()
                URLS[key] = (time.time(), found, t.get("headers"), t["dur"])
                return found
            if found:
                CACHE[key] = found
                return found
        path, why = None, ("API key nahi hai (RITESH_API_KEY / MUSIC_API_KEY / RUHI_API_KEY set karein)" if not YT_KEY else "API download fail")
        if YT_KEY:
            try:
                path = await asyncio.wait_for(api_download(t), 240)
            except Exception as e:
                why = str(e) if isinstance(e, RuntimeError) else type(e).__name__
        if not path:
            try:
                if t.get("video"):
                    path = await asyncio.wait_for(asyncio.to_thread(_video_file, t), 240)
                else:
                    path = (await M.music_fetch_file(t["id"], query_hint=t.get("url") or t["title"]))[0]
            except Exception as e:
                print(f"[MUSIC-VC] backup: {type(e).__name__}")
                raise RuntimeError(f"Download fail ({why}). Thodi der baad try karo.") from None
        CACHE[key] = path
        for k in list(CACHE)[:-15]:
            if not in_use(CACHE[k]):
                try:
                    os.remove(CACHE[k])
                except OSError:
                    pass
                CACHE.pop(k, None)
        return path
    finally:
        LOADING.pop(key, None)


async def download(t):
    key = ("v:" if t.get("video") else "a:") + (t["id"] or t["title"])
    if t.get("no_direct"):
        key = "f" + key
    if key in CACHE and os.path.exists(CACHE[key]):
        t["path"] = CACHE[key]
        return CACHE[key]
    hit = URLS.get(key)
    if hit and time.time() - hit[0] < 1800:
        _, t["path"], t["headers"], dur = hit
        t["dur"] = t["dur"] or dur
        return t["path"]
    if key not in LOADING:
        LOADING[key] = asyncio.create_task(_fetch(key, t))
    path = await asyncio.shield(LOADING[key])
    t["path"] = path
    return path


def _audio_file(t):
    import yt_dlp, tempfile
    vid = t["id"]
    src = f"https://youtu.be/{vid}" if re.fullmatch(r"[A-Za-z0-9_-]{11}", vid) else f"ytsearch1:{t['title']}"
    opts = {"format": "bestaudio[abr<=160]/bestaudio/best", "noplaylist": True, "quiet": True,
            "no_warnings": True, "socket_timeout": 8, "max_filesize": 50 * 1024 * 1024,
            "outtmpl": os.path.join(tempfile.gettempdir(), "yt_%(id)s.%(ext)s")}
    if os.getenv("YT_COOKIES"):
        opts["cookiefile"] = os.getenv("YT_COOKIES")
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(src, download=True)
        if "entries" in info:
            info = info["entries"][0]
        done = info.get("requested_downloads") or []
        path = (done[0].get("filepath") if done else None) or y.prepare_filename(info)
    if not os.path.isfile(path) or os.path.getsize(path) < 10240:
        raise RuntimeError("audio file nahi bani")
    return path


async def warm(t):
    """Gaane ki local file pehle se bana lo: turant chalega aur atkega nahi."""
    if t.get("video"):
        return None
    key = "a:" + (t["id"] or t["title"])
    if key in CACHE and os.path.exists(CACHE[key]):
        return CACHE[key]
    try:
        path = await asyncio.wait_for(asyncio.to_thread(_audio_file, t), 90)
    except Exception as e:
        print(f"[MUSIC-VC] warm: {type(e).__name__}")
        return None
    CACHE[key] = t["path"] = path
    return path


async def autoplay_pick(s):
    """User ke mind (taste/lang/mood) ke hisaab se naya gaana — cross-lang nahi, repeat kam."""
    lang = s.get("lang") or "hindi"
    mood = s.get("mood") or ""
    # majority lang from recent taste
    if s.get("taste"):
        langs = [x.get("lang") for x in s["taste"][-8:] if x.get("lang")]
        if langs:
            lang = max(set(langs), key=langs.count)
            s["lang"] = lang
        moods = [x.get("mood") for x in s["taste"][-8:] if x.get("mood")]
        if moods and not mood:
            mood = max(set(moods), key=moods.count)
            s["mood"] = mood

    singers = OLD_SINGERS if mood == "old" and lang == "hindi" else SINGERS.get(lang, ("",))
    kind = mood or random.choice(("new", "hit", "superhit", "latest"))
    year = time.strftime("%Y")
    liked = list({x["artist"] for x in (s.get("taste") or []) if x.get("artist") and x.get("lang") == lang})
    random.shuffle(liked)
    queries = [f"{a} {kind} song" for a in liked[:3]]
    rest = (
        [f"{lang} {kind} song {n}".strip() for n in singers if n]
        + [f"{lang} {kind} song {year}", f"{lang} {kind} gana", f"{lang} latest song {year}"]
    )
    if lang == "english":
        rest += [f"english {kind} song {year}", f"pop {kind} {year}"]
    if lang == "bhojpuri":
        rest += [f"bhojpuri {kind} gana {year}", "bhojpuri superhit song"]
    random.shuffle(rest)
    heard = set(s.get("hist") or [])
    for q in (queries + rest)[:8]:
        try:
            res = await search(q, "Autoplay")
        except Exception as e:
            print(f"[MUSIC-VC] autoplay search: {type(e).__name__}")
            continue
        found = [
            t for t in res
            if not str(t["id"]).startswith("annie:")
            and (not t["dur"] or (90 <= t["dur"] < 600))
            and song_key(t["title"]) not in heard
            and not re.search(r"jukebox|nonstop|non stop|playlist|mashup|full album|hour", t["title"].lower())
        ]
        if found:
            t = random.choice(found[:6])
            t.update(lang=lang, mood=mood)
            return t
    if getattr(M, "MUSIC_KEYS", None):
        q = random.choice(rest) if rest else f"{lang} song"
        return track({"id": f"annie:{q}", "title": q, "channel": "AnnieMusic 🎵", "url": q}, "Autoplay") | {"lang": lang, "mood": mood}
    return None


def cleanup(t):
    if t:
        t["path"] = None
        t.pop("no_direct", None)


async def card(t):
    from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont, ImageOps
    raw = None
    if t["thumb"]:
        try:
            async with httpx.AsyncClient(timeout=6, follow_redirects=True) as h:
                raw = (await h.get(t["thumb"])).content
        except Exception:
            pass

    def draw():
        here = os.path.dirname(os.path.abspath(__file__))
        try:
            art = Image.open(io.BytesIO(raw)).convert("RGB")
        except Exception:
            art = Image.new("RGB", (800, 800), (60, 0, 40))
        bg = Image.open(os.path.join(here, "frank_banner.jpg")).convert("RGB")

        hexa = [(357, 190), (603, 320), (603, 586), (357, 726), (111, 586), (111, 320)]
        mask = Image.new("L", bg.size, 0)
        ImageDraw.Draw(mask).polygon(hexa, fill=255)
        cover = Image.new("RGB", bg.size)
        cover.paste(ImageOps.fit(art, (492, 536)), (111, 190))
        bg.paste(cover, (0, 0), mask)
        d = ImageDraw.Draw(bg)

        def font(n, text=""):
            deva = re.search("[\u0900-\u097f]", text)
            names = ["NotoSansDevanagari-Bold.ttf"] if deva else ["DejaVuSans-Bold.ttf"]
            for name in names + [os.path.join(here, "Arimo.ttf"), os.path.join(here, "font.ttf")]:
                try:
                    return ImageFont.truetype(name, n)
                except OSError:
                    pass
            return ImageFont.load_default(n)

        def clip(x, f, width):
            if d.textlength(x, font=f) <= width:
                return x
            while x and d.textlength(x + "…", font=f) > width:
                x = x[:-1]
            return x + "…"

        def center(x, y, text, f, fill):
            d.text((x, y), text, font=f, fill=fill, anchor="mm", stroke_width=2, stroke_fill=(0, 0, 0))

        # purana title / singer / time dhak kar naya likho
        d.rounded_rectangle((742, 298, 1606, 466), 18, fill=(10, 6, 22))
        tf = font(56, t["title"])
        first, words = "", t["title"].split()
        while words and d.textlength(f"{first} {words[0]}".strip(), font=tf) <= 810:
            first = f"{first} {words.pop(0)}".strip()
        rest = " ".join(words)
        if not first:
            first, rest = clip(rest, tf, 810), ""
        if rest:
            center(1175, 343, first, tf, "white")
            center(1175, 414, clip(rest, tf, 810), tf, (255, 214, 40))
        else:
            center(1175, 378, first, tf, "white")
        d.rounded_rectangle((1036, 472, 1404, 542), 22, fill=(16, 8, 34))
        af = font(44, t["artist"])
        center(1220, 507, clip(t["artist"], af, 360), af, (60, 240, 255))
        d.rectangle((696, 652, 1584, 697), fill=(13, 8, 30))
        d.rounded_rectangle((708, 668, 1575, 682), 7, fill=(90, 100, 160))
        d.ellipse((704, 656, 742, 694), fill="white", outline=(255, 40, 80), width=4)
        for box in ((700, 698, 832, 736), (1470, 698, 1580, 736)):
            d.rectangle(box, fill=(13, 8, 30))
        d.text((706, 716), "00:00", font=font(34), fill="white", anchor="lm")
        d.text((1572, 716), clock(t["dur"]) if t["dur"] else "LIVE", font=font(34), fill="white", anchor="rm")
        out = io.BytesIO()
        bg.save(out, "JPEG", quality=90)
        out.seek(0)
        return out

    return await asyncio.to_thread(draw)


def clock(n):
    return f"{int(n) // 60}:{int(n) % 60:02d}"


def position(s):
    return s["elapsed"] + (0 if s["paused"] else time.time() - s["start"])


def caption(s):
    t = s["cur"]
    title = html.escape(t["title"][:60])
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", t["id"]):
        title = f'<a href="https://youtu.be/{t["id"]}">{title}</a>'
    head = "⏸ PAUSED" if s["paused"] else "➲ STARTED STREAMING |"
    return (
        f"<b>{head}</b>\n\n"
        f"<blockquote>❍ <b>ᴛɪᴛʟᴇ :</b> {title}\n"
        f"❍ <b>ᴅᴜʀᴀᴛɪᴏɴ :</b> {clock(t['dur']) + ' ᴍɪɴᴜᴛᴇs' if t['dur'] else 'ʟɪᴠᴇ'}\n"
        f"❍ <b>ʀᴇǫᴜᴇsᴛᴇᴅ ʙʏ :</b> {t.get('by_html') or html.escape(t['by'][:40])}\n"
        f"❍ <b>ᴠᴏʟ :</b> {s['vol']}  •  <b>ǫᴜᴇᴜᴇ :</b> {len(s['q'])}</blockquote>\n"
        f"<blockquote>⚡ <b>ᴍᴀᴅᴇ ʙʏ :</b> {html.escape(M.DEVELOPER)}</blockquote>"
    )


def btn(text, key, style):
    try:
        return InlineKeyboardButton(text, callback_data=f"mp:{key}", api_kwargs={"style": style})
    except TypeError:
        return InlineKeyboardButton(text, callback_data=f"mp:{key}")


def buttons(s):
    dur = s["cur"]["dur"] if s["cur"] else 0
    pos = min(position(s), dur) if dur else position(s)
    n = max(0, min(6, int(6 * pos / dur))) if dur else 6
    bar = f"{clock(pos)} {'━' * n}♬{'─' * (6 - n)} {clock(dur) if dur else 'LIVE'}"
    auto, loop = s.get("auto"), s["loop"]
    return InlineKeyboardMarkup([
        [btn(bar, "time", "primary")],
        [btn("▷", "resume", "success"), btn("II", "pause", "primary"), btn("↻", "replay", "primary"),
         btn("⏭", "skip", "primary"), btn("▢", "stop", "danger")],
        [btn("🔉", "voldown", "primary"), btn("🔇" if s["muted"] else "🔈", "mute", "danger"),
         btn("🔊", "volup", "success")],
        [btn("Auto ✅" if auto else "Auto ❌", "auto", "success" if auto else "primary"),
         btn("Loop ✅" if loop else "Loop ❌", "loop", "success" if loop else "primary"),
         btn("🔀", "shuffle", "primary")],
        [btn("📜 Queue", "queue", "success"), btn("🧹", "clean", "primary"), btn("✘ Close", "close", "danger")],
    ])


async def refresh_card(cid, full=True):
    s = st(cid)
    if not s["msg"] or not s["cur"]:
        return
    try:
        if full:
            await s["msg"].edit_caption(caption=caption(s), parse_mode="HTML", reply_markup=buttons(s))
        else:
            await s["msg"].edit_reply_markup(reply_markup=buttons(s))
    except Exception:
        pass


async def ticker(cid, gen):
    while True:
        await asyncio.sleep(20)
        s = S.get(cid)
        if not s or s["gen"] != gen or not s["cur"]:
            return
        if not s["paused"]:
            await refresh_card(cid, full=False)


def remember(bot, msg):
    if not msg:
        return
    try:
        M.schedule_delete(type("C", (), {"bot": bot})(), msg.chat_id, msg.message_id, delay=3600)
    except Exception:
        pass


def clean_junk(age=600):
    """Purani / bina use wali download files hatao. Chalta aur queue wala gaana safe rehta hai."""
    import glob, tempfile
    now, tmp, count, freed = time.time(), tempfile.gettempdir(), 0, 0
    paths = set(CACHE.values())
    for pat in ("yt_*", "v_*"):
        paths.update(glob.glob(os.path.join(tmp, pat)))
    for p in paths:
        try:
            if not os.path.isfile(p) or in_use(p) or now - os.path.getmtime(p) < age:
                continue
            if not p.endswith((".mp3", ".mp4", ".m4a", ".webm", ".part", ".ytdl")):
                continue
            size = os.path.getsize(p)
            os.remove(p)
            count, freed = count + 1, freed + size
        except OSError:
            pass
    for k in [k for k, p in CACHE.items() if not os.path.exists(p)]:
        CACHE.pop(k, None)
    FOUND.clear()
    return count, freed / 1048576


async def midnight_loop():
    """Har ghante auto kachra safai."""
    while True:
        await asyncio.sleep(3600)
        try:
            count, mb = await asyncio.to_thread(clean_junk, 3600)
            if count:
                print(f"[MUSIC-VC] auto clean: {count} files, {mb:.1f} MB")
        except Exception as e:
            print(f"[MUSIC-VC] auto clean: {type(e).__name__}")


async def repeat(cid, gen):
    s = st(cid)
    async with s["lock"]:
        if gen != s["gen"] or not s["cur"]:
            return
        try:
            await stream(cid, await download(s["cur"]), s["cur"].get("video", False), headers=s["cur"].get("headers"))
            s.update(start=time.time(), elapsed=0, paused=False)
            return
        except Exception as e:
            print(f"[MUSIC-VC] loop: {type(e).__name__}")
            s["loop"] = False
    await advance(cid, gen)


async def resume_broken(cid, gen, at):
    """Gaana beech me kat gaya: wahi se dobara chalao (3 baar tak)."""
    s = st(cid)
    t = s["cur"]
    if gen != s["gen"] or not t:
        return
    t["retries"] = t.get("retries", 0) + 1
    if t["retries"] <= 3:
        try:
            path = await warm(t)
            if not path:
                URLS.pop(("v:" if t.get("video") else "a:") + (t["id"] or t["title"]), None)
                path = await download(t)
            async with s["lock"]:
                if gen != s["gen"]:
                    return
                await stream(cid, path, t.get("video", False), seek=at, headers=t.get("headers"))
                s.update(start=time.time(), elapsed=at, paused=False)
            return
        except Exception as e:
            print(f"[MUSIC-VC] resume: {type(e).__name__}: {e}")
    await advance(cid, gen)


async def drop_card(s):
    if s["msg"]:
        msg, s["msg"] = s["msg"], None
        try:
            await msg.edit_reply_markup(reply_markup=None)
        except Exception:
            pass


async def _upgrade_card(s, cid, gen, msg):
    """Generated banner ko background me banao; playback/status card ko block na karo."""
    try:
        photo = await card(s["cur"])
        if s.get("gen") != gen or s.get("msg") is not msg:
            return
        from telegram import InputMediaPhoto
        await msg.edit_media(
            media=InputMediaPhoto(media=photo, caption=caption(s), parse_mode="HTML"),
            reply_markup=buttons(s),
        )
    except Exception as e:
        print(f"[MUSIC-VC] banner upgrade: {type(e).__name__}: {e}")


async def send_card(s, cid):
    t, bot = s["cur"], s["bot"]
    # Show a responsive text/thumbnail card first. Heavy custom banner rendering
    # and thumbnail download happen after the controls are already visible.
    try:
        if t.get("thumb"):
            s["msg"] = await bot.send_photo(
                cid, t["thumb"], caption=caption(s), parse_mode="HTML", reply_markup=buttons(s)
            )
        else:
            s["msg"] = await bot.send_message(
                cid, caption(s), parse_mode="HTML", reply_markup=buttons(s)
            )
    except Exception:
        try:
            s["msg"] = await bot.send_message(
                cid, caption(s), parse_mode="HTML", reply_markup=buttons(s)
            )
        except Exception:
            s["msg"] = None
    remember(bot, s["msg"])
    if s["msg"]:
        asyncio.create_task(_upgrade_card(s, cid, s["gen"], s["msg"]))


async def stream(cid, path, video=False, seek=0, headers=None):
    _, call = await assistant()
    from pytgcalls.types import MediaStream
    kw = {} if video else {"video_flags": MediaStream.Flags.IGNORE}
    if isinstance(path, str) and path.startswith(("http://", "https://")):
        # Direct YouTube/API streams can briefly stall or close their HTTP socket.
        # Ask FFmpeg to reconnect instead of ending the Telegram voice stream early.
        kw["ffmpeg_parameters"] = (
            "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 "
            "-reconnect_on_network_error 1 -reconnect_on_http_error 5xx -rw_timeout 15000000"
        )
    if seek:
        kw["ffmpeg_parameters"] = f"-ss {int(seek)} " + kw.get("ffmpeg_parameters", "")
    if headers and str(path).startswith("http"):
        kw["headers"] = headers
    if video:
        from pytgcalls.types import VideoQuality
        kw["video_parameters"] = VideoQuality.SD_480p if os.getenv("VPLAY_HEIGHT") == "480" else VideoQuality.HD_720p
    try:
        from pytgcalls.types import AudioQuality
        kw["audio_parameters"] = AudioQuality.MEDIUM
    except ImportError:
        pass
    try:
        await asyncio.wait_for(call.play(cid, MediaStream(path, **kw)), VC_TIMEOUT)
    except asyncio.TimeoutError:
        await leave(cid)
        raise VCTimeout(f"{VC_TIMEOUT}s me VC join nahi hua") from None
    try:
        await call_do(("resume", "resume_stream"), cid)
    except Exception:
        pass
    bg(call_do(("change_volume_call",), cid, st(cid)["vol"]))


async def _pick(s):
    t = await autoplay_pick(s)
    if t:
        await download(t)
        if s.get("picking") is asyncio.current_task():
            s["next"] = t
    return t


async def prefetch(s):
    try:
        if s["q"]:
            t = s["q"][0]
            await download(t)
            await warm(t)
        elif s["auto"] and not s["next"]:
            task = s.get("picking")
            if not task or task.done():
                task = s["picking"] = bg(_pick(s))
            t = await asyncio.shield(task)
            if t:
                await warm(t)
    except Exception as e:
        print(f"[MUSIC-VC] prefetch: {type(e).__name__}: {e}")


async def next_track(s):
    t = s["q"].pop(0) if s["q"] else None
    if not t and s["auto"]:
        ready, s["next"] = s["next"], None
        task, s["picking"] = s.get("picking"), None
        if not ready and task:                  # jo pehle se dhundh raha hai usi ka wait
            await asyncio.wait({task})
            if not task.cancelled() and not task.exception():
                ready = task.result()
        # same lang prefer — cross-lang autoplay band
        if ready and (ready.get("lang") or s["lang"]) == s["lang"]:
            t = ready
        else:
            t = await autoplay_pick(s)
    if not t:
        return None, None
    try:
        return t, await download(t)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        e.track = t
        raise


def vc_blocked(e):
    name, text = type(e).__name__, str(e).lower()
    return (
        name == "VCTimeout" or "assistant_session" in text or "GroupCall" in name or "ChatAdminRequired" in name or "admin privileges" in text
        or "chat_admin_required" in text or "groupcall_forbidden" in text
        or "participant_join_missing" in text or "join as" in text
    )


ADMIN_HELP = (
    "🎙 <b>Voice Chat me nahi aa paya / play nahi hua.</b>\n\n"
    "1️⃣ Group me <b>Voice Chat start</b> karo\n"
    "2️⃣ <b>Assistant</b> (string session wala account) ko <b>Admin</b> banao\n"
    "3️⃣ Permission: <b>Manage Video Chats</b> ON rakho\n"
    "4️⃣ Phir <code>/play</code> likho\n\n"
    "Agar pehle se admin hai to <code>/reload</code> try karo."
)


async def advance(cid, gen=None):
    """Agla gaana. Skip solid: gen lock + loader cancel + temporary fail pe next try."""
    s = st(cid)
    async with s["lock"]:
        if gen is not None and gen != s["gen"]:
            return
        s["gen"] += 1
        mine = s["gen"]
        old, s["cur"] = s["cur"], None
        cleanup(old)
        await drop_card(s)
        fail_count = 0
        for _ in range(5):
            t = None
            try:
                loader = s["loader"] = asyncio.create_task(next_track(s))
                await asyncio.wait({loader})
                if s["loader"] is loader:
                    s["loader"] = None
                if mine != s["gen"]:
                    return
                if loader.cancelled():
                    continue
                t, path = loader.result()
                if not t:
                    break
                if not t["dur"]:
                    t["dur"] = int(await M._vc_duration(path, 0) or 0)
                try:
                    await stream(cid, path, t.get("video", False), headers=t.get("headers"))
                except Exception as e:
                    if not str(path).startswith("http") or vc_blocked(e):
                        raise
                    t["no_direct"] = True
                    URLS.clear()
                    path = await download(t)
                    await stream(cid, path, t.get("video", False))
                if mine != s["gen"]:
                    await leave(cid)
                    cleanup(t)
                    return
            except asyncio.CancelledError:
                continue
            except Exception as e:
                t = t or getattr(e, "track", None)
                cleanup(t)
                print(f"[MUSIC-VC] play: {type(e).__name__}: {e}")
                if isinstance(e, VCTimeout) or "assistant_session" in str(e).lower():
                    await say(s, cid, f"⚠️ {html.escape(str(e))}\nVC band/chalu karke /play dobara bhejo.")
                    break                             # baar-baar retry nahi
                if vc_blocked(e):
                    s["q"].clear()
                    s["next"] = None
                    await say(s, cid, ADMIN_HELP)
                    break
                fail_count += 1
                await say(s, cid, f"❌ Play nahi hua: {html.escape(str(e)[:100] or type(e).__name__)}")
                if fail_count >= 4:
                    break
                continue
            s.update(cur=t, start=time.time(), elapsed=0, paused=False, muted=False, count=s["count"] + 1)
            s["hist"] = (s["hist"] + [song_key(t["title"])])[-150:]
            _store(cid, "music_hist", s["hist"])
            if t["by"] == "Autoplay":
                s["lang"] = t.get("lang") or s["lang"]
                if t.get("mood"):
                    s["mood"] = t["mood"]
            await send_card(s, cid)
            s["tick"] = asyncio.create_task(ticker(cid, mine))
            asyncio.create_task(prefetch(s))
            return
        # queue/auto khatam ya blocked — VC leave
        await leave(cid)
        if s["bot"]:
            try:
                remember(s["bot"], await s["bot"].send_message(cid, ended_text(), parse_mode="HTML"))
            except Exception:
                pass


async def say(s, cid, text):
    """Network fail pe ek baar retry — player atke nahi."""
    bot = s.get("bot")
    if not bot:
        return
    for attempt in range(2):
        try:
            await bot.send_message(cid, text, parse_mode="HTML")
            return
        except Exception as e:
            print(f"[MUSIC-VC] send try {attempt+1}: {type(e).__name__}")
            await asyncio.sleep(0.6)


def cancel_loading(s):
    t = s.get("loader")
    if t and not t.done():
        t.cancel()
        return True
    return False


async def leave(cid):
    if A["call"]:
        try:
            await call_do(("leave_call", "leave_group_call"), cid)
        except Exception:
            pass


async def stop(cid):
    s = st(cid)
    s["gen"] += 1
    cancel_loading(s)
    s["next"] = s["picking"] = None
    cleanup(s["cur"])
    for t in s["q"]:
        cleanup(t)
    s["q"].clear()
    s["cur"] = None
    await drop_card(s)
    await leave(cid)


_END_EVENT_GEN = {}

async def on_stream_update(*args):
    u = args[-1]
    name = type(u).__name__
    if name not in ("StreamEnded", "StreamAudioEnded"):
        return
    cid = u.chat_id
    s = S.get(cid)
    t = s["cur"] if s else None
    if not s or not t:
        return
    gen = s["gen"]
    # PyTgCalls may emit both audio-ended and stream-ended for the same track.
    # Process only one event per generation, otherwise two tasks race and skip tracks.
    if _END_EVENT_GEN.get(cid) == gen:
        return
    _END_EVENT_GEN[cid] = gen
    elapsed = position(s)
    if t.get("dur") and elapsed < t["dur"] - 15:
        # agli baar ka end event dobara pakda jaye
        _END_EVENT_GEN.pop(cid, None)
        if not t.get("resuming"):
            t["resuming"] = True

            async def fix():
                try:
                    await resume_broken(cid, gen, int(elapsed))
                finally:
                    t["resuming"] = False

            bg(fix())
    else:
        bg(repeat(cid, gen) if s["loop"] else advance(cid, gen))


async def control(cid, key):
    s = st(cid)
    if key == "auto":
        s["auto"] = not s["auto"]
        _save_autoplay(cid, s["auto"])
        if s["auto"] and s["cur"]:
            bg(prefetch(s))
        bg(refresh_card(cid))
        return f"🔁 Autoplay {'ON' if s['auto'] else 'OFF'}"
    if key == "queue":
        rows = [f"{i}. {t['title'][:35]}" for i, t in enumerate(s["q"][:5], 1)]
        now = f"▶️ {s['cur']['title'][:35]}\n" if s["cur"] else ""
        return (now + "\n".join(rows)) or "Queue khali hai"
    if key == "clean":
        count, mb = await asyncio.to_thread(clean_junk)
        return f"🧹 Safai ho gayi: {count} files, {mb:.1f} MB khali"
    if not s["cur"]:
        if s["loader"] and key == "skip":
            # chalta hua advance() khud agle gaane par chala jata hai
            cancel_loading(s)
            return "⏭ Skip"
        if s["loader"] and key == "stop":
            await stop(cid)
            return "⏹ Band kar diya"
        return "Abhi kuch nahi baj raha"
    if key == "skip":
        await advance(cid, s["gen"])
        return "⏭ Skip"
    if key == "stop":
        await stop(cid)
        return "⏹ Band kar diya"
    if key == "replay":
        await stream(cid, await download(s["cur"]), s["cur"].get("video", False), headers=s["cur"].get("headers"))
        s.update(start=time.time(), elapsed=0, paused=False)
        bg(refresh_card(cid))
        return "↻ Dobara shuru"
    if key in ("pause", "resume"):
        if (key == "resume") != s["paused"]:
            return "👍 Pehle se hi aisa hai"
        if s["paused"]:
            await call_do(("resume", "resume_stream"), cid)
            s["start"] = time.time()
            s["paused"] = False
        else:
            await call_do(("pause", "pause_stream"), cid)
            s["elapsed"] = position(s)
            s["paused"] = True
        bg(refresh_card(cid))
        return "⏸ Paused" if s["paused"] else "▶️ Resumed"
    if key == "mute":
        await call_do(("unmute", "unmute_stream") if s["muted"] else ("mute", "mute_stream"), cid)
        s["muted"] = not s["muted"]
        bg(refresh_card(cid))
        return "🔇 Muted" if s["muted"] else "🔊 Unmuted"
    if key == "loop":
        s["loop"] = not s["loop"]
        bg(refresh_card(cid))
        return f"🔂 Loop {'ON' if s['loop'] else 'OFF'}"
    if key == "shuffle":
        if len(s["q"]) < 2:
            return "🔀 Shuffle ke liye queue me 2+ gaane chahiye"
        random.shuffle(s["q"])
        bg(prefetch(s))
        return "🔀 Queue mix ho gayi"
    if key in ("volup", "voldown"):
        vol = max(1, min(200, s["vol"] + (20 if key == "volup" else -20)))
        await call_do(("change_volume_call",), cid, vol)
        s["vol"] = vol
        bg(refresh_card(cid))
        return f"🔊 Volume {vol}"
    return ""


def mention(user, message=None):
    if message is not None and getattr(message, "sender_chat", None) and message.sender_chat.id == message.chat_id:
        return "ᴀɴᴏɴʏᴍᴏᴜs ᴀᴅᴍɪɴ"
    return f'<a href="tg://user?id={user.id}">{html.escape((user.first_name or "User")[:40])}</a>'


def queue_card(t, pos):
    title = html.escape(t["title"][:70])
    return (
        f"<b>➲ ᴀᴅᴅᴇᴅ ᴛᴏ ǫᴜᴇᴜᴇ ᴀᴛ #{pos}</b>\n\n"
        f"<blockquote>≛ <b>ᴛɪᴛʟᴇ :</b> {title}\n"
        f"≛ <b>ᴅᴜʀᴀᴛɪᴏɴ :</b> {clock(t['dur']) + ' ᴍɪɴᴜᴛᴇs' if t['dur'] else 'ʟɪᴠᴇ'}\n"
        f"≛ <b>ʀᴇǫᴜᴇsᴛᴇᴅ ʙʏ :</b> {t.get('by_html') or html.escape(t['by'][:40])}</blockquote>"
    )


def queue_buttons(t=None):
    return InlineKeyboardMarkup(([[btn("▶️ ABHI PLAY KARO", f"now:{t['qid']}", "success")]] if t else []) + [
        [btn("▶️", "resume", "success"), btn("⏸", "pause", "primary"), btn("⏭", "skip", "primary"), btn("⏹", "stop", "danger")],
        [btn("🔀 Shuffle", "shuffle", "primary"), btn("🧹 Clean", "clean", "success")],
        [btn("☠️ Close", "close", "danger")],
    ])


def ended_text(by="", word="ᴇɴᴅᴇᴅ/sᴛᴏᴩᴩᴇᴅ"):
    return f"⌦ <b>sᴛʀᴇᴀᴍ {word}</b> ♪" + (f"\n│\n└❐ <b>ʙʏ :</b> {by} ♫." if by else "")


async def is_admin(bot, chat_id, user_id, message=None):
    if message is not None and getattr(message, "sender_chat", None) and message.sender_chat.id == chat_id:
        return True
    if user_id in M.ADMIN_IDS:
        return True
    at, ids = ADMINS.get(chat_id, (0, set()))
    if time.time() - at > 600:
        try:
            ids = {m.user.id for m in await bot.get_chat_administrators(chat_id)}
            ADMINS[chat_id] = (time.time(), ids)
        except Exception as e:
            print(f"[MUSIC-VC] admins: {type(e).__name__}")
            return False
    return user_id in ids


def vote_text():
    return (
        "<b>ᴀᴅᴍɪɴ ʀɪɢʜᴛs ɴᴇᴇᴅᴇᴅ</b>\n\nʀᴇғʀᴇsʜ ᴀᴅᴍɪɴ ᴄᴀᴄʜᴇ ᴠɪᴀ : /reload\n\n"
        f"» {VOTES_NEEDED} ᴠᴏᴛᴇs ɴᴇᴇᴅᴇᴅ ғᴏʀ ᴘᴇʀғᴏʀᴍɪɴɢ ᴛʜɪs ᴀᴄᴛɪᴏɴ."
    )


def vote_kb(key, count=0):
    label = "ᴠᴏᴛᴇ" + (f"  {count}/{VOTES_NEEDED}" if count else "")
    return InlineKeyboardMarkup([[btn(label, f"vote:{key}", "primary")]])


async def ask_vote(bot, cid, key):
    s = st(cid)
    v = VOTES.get((cid, key))
    if v and v["gen"] == s["gen"] and time.time() - v["at"] < 180:
        return
    VOTES[(cid, key)] = {"users": set(), "gen": s["gen"], "at": time.time()}
    remember(bot, await bot.send_message(cid, vote_text(), parse_mode="HTML", reply_markup=vote_kb(key)))


async def perform(bot, cid, key, by):
    s = st(cid)
    if not s["cur"] and not s["loader"] and key not in ("auto", "queue", "clean"):
        return "Abhi kuch nahi baj raha"
    if key in ("skip", "stop"):
        VOTES.pop((cid, key), None)
        word = "sᴋɪᴩᴩᴇᴅ" if key == "skip" else "ᴇɴᴅᴇᴅ/sᴛᴏᴩᴩᴇᴅ"
        async def note():
            remember(bot, await bot.send_message(cid, ended_text(by, word), parse_mode="HTML"))

        bg(note())
        if key == "skip":
            if not cancel_loading(s):
                gen = s["gen"]
                if s["q"]:                       # pehle ready karo, tab tak purana bajta rahe
                    try:
                        await download(s["q"][0])
                    except Exception:
                        pass
                await advance(cid, gen)
        else:
            await stop(cid)
        return ""
    return await control(cid, key)


async def loading_anim(note, who):
    word = "ᴍᴜsɪᴄ ʟᴏᴀᴅɪɴɢ"
    try:
        for n, i in enumerate((5, 9, len(word)), 1):
            await asyncio.sleep(0.6)
            await note.edit_text(
                f"🎧 <b>{word[:i]}</b>▌\n<code>{'▰' * n * 4}{'▱' * (12 - n * 4)}</code>\n♡ {who}",
                parse_mode="HTML")
    except asyncio.CancelledError:
        raise
    except Exception:
        pass


async def cmd_play(update, context):
    msg, chat, user = update.effective_message, update.effective_chat, update.effective_user
    bot, q = context.bot, " ".join(context.args or []).strip()
    name = msg.text.split()[0][1:].split("@")[0].lower()
    video = name.startswith("vplay")
    force = name.endswith("force")
    if force and not await is_admin(bot, chat.id, user.id, msg):
        await bot.send_message(chat.id, "❌ Force play sirf admin kar sakte hain")
        return
    if not q:
        await bot.send_message(chat.id, "🎵 Use: /play gaane ka naam")
        return
    who = mention(user, msg)
    note = await bot.send_message(chat.id, f"𝐌𝐮𝐬𝐢𝐜 𝐋𝐨𝐚𝐝𝐢𝐧𝐠 𝐅𝐨𝐫 ♡ {who}", parse_mode="HTML")
    anim = asyncio.create_task(loading_anim(note, who))
    s = st(chat.id)
    lang, mood = detect_lang(q, s.get("lang") or "hindi"), detect_mood(q)

    async def find():
        found = await search(q, user.first_name or "User")
        if found:
            t = found[0]
            t["video"] = video
            t["by_html"] = who
            t["lang"] = detect_lang(f"{q} {t['title']}", lang)
            t["mood"] = mood or detect_mood(t["title"])
            asyncio.create_task(download(t)).add_done_callback(lambda x: x.cancelled() or x.exception())
        return found

    joined, found = await asyncio.gather(ensure_joined(bot, chat), find(), return_exceptions=True)
    anim.cancel()
    await asyncio.gather(anim, return_exceptions=True)
    err = next((x for x in (joined, found) if isinstance(x, BaseException)), None)
    if isinstance(err, (Banned, NoLink)):
        text, kb = join_error(err)
        await note.edit_text(text, parse_mode="HTML", reply_markup=kb)
        return
    if err:
        await note.edit_text(f"❌ {str(err)[:150] or type(err).__name__}")
        return
    if not found:
        await note.edit_text("❌ <b>Ye gaana nahi mila.</b>\nNaam ke saath singer bhi likho.", parse_mode="HTML")
        return
    s["bot"] = bot
    if len(s["q"]) >= 30:
        await note.edit_text("📜 Queue full hai (30).")
        return
    # A manually requested song always has priority over an autoplay prefetch.
    # Queue is consumed before autoplay in next_track(); clear stale prefetched
    # autoplay as an extra guard against a loader already preparing it.
    found[0]["qid"] = f"{msg.message_id}"
    s["q"].insert(0 if force else len(s["q"]), found[0])
    if s.get("next") and s["next"].get("by") == "Autoplay":
        s["next"] = None
    learn_taste(chat.id, s, found[0])
    if not force and (s["cur"] or s["lock"].locked()):
        await note.edit_text(queue_card(found[0], len(s["q"])), parse_mode="HTML", reply_markup=queue_buttons(found[0]))
        remember(bot, note)
        bg(prefetch(s))
        bg(refresh_card(chat.id, full=False))
        return
    if force and s["lock"].locked():
        cancel_loading(s)    # loader khud queue ka pehla (yahi) gaana uthayega
    else:
        await advance(chat.id)
    try:
        await note.delete()
    except Exception:
        pass


async def cmd_volume(update, context):
    chat = update.effective_chat
    if not await is_admin(context.bot, chat.id, update.effective_user.id, update.effective_message):
        await context.bot.send_message(chat.id, "❌ Ye sirf group admin kar sakte hain")
        return
    s = st(chat.id)
    try:
        s["vol"] = max(1, min(200, int(context.args[0])))
    except (IndexError, ValueError):
        await context.bot.send_message(chat.id, f"🔊 Volume: {s['vol']}\nUse: /volume 1-200")
        return
    if s["cur"]:
        try:
            await call_do(("change_volume_call",), chat.id, s["vol"])
        except Exception:
            await context.bot.send_message(chat.id, "❌ Assistant ko 'Manage Video Chats' permission do")
            return
    await context.bot.send_message(chat.id, f"🔊 Volume {s['vol']}")


HELP = (
    "🎵 <b>ᴍᴜsɪᴄ ᴄᴏᴍᴍᴀɴᴅs</b>\n\n"
    "<blockquote>/play naam — gaana bajao\n/vplay naam — HD video chalao\n/skip /next — agla gaana\n/pause /resume — roko / chalao\n"
    "/stop /end — band karo\n/queue — line dekho\n/autoplay — apne aap agla (mood ke hisaab se)\n/volume 1-200 — awaaz\n/seek 30 /seekback 30 — aage peeche\n/playforce naam — turant bajao\n"
    "/vcmute /vcunmute — mute\n/loop — ek gaana repeat\n/shuffle — queue mix\n/clean — kachra safai\n/refresh — atak jaye to\n/reload — admin list refresh</blockquote>\n"
    "💡 Example: <code>/play bhojpuri sad song</code>\n"
    "💡 Autoplay user ke mind (Hindi/Bhojpuri/English + mood) se naya gaana bajata hai."
)


async def cmd_musicmenu(update, context):
    if context.args:
        await cmd_play(update, context)
        raise ApplicationHandlerStop
    await context.bot.send_message(update.effective_chat.id, HELP, parse_mode="HTML")
    raise ApplicationHandlerStop


async def cmd_control(update, context):
    msg, cid, bot = update.effective_message, update.effective_chat.id, context.bot
    name = msg.text.split()[0][1:].split("@")[0].lower()
    key = {
        "skip": "skip", "next": "skip", "stop": "stop", "end": "stop",
        "pause": "pause", "resume": "resume", "vcmute": "mute", "vcunmute": "mute",
        "autoplay": "auto", "queue": "queue", "loop": "loop", "shuffle": "shuffle", "clean": "clean",
    }[name]
    s = st(cid)
    s["bot"] = s["bot"] or bot
    if key != "queue" and not await is_admin(bot, cid, update.effective_user.id, msg):
        if key in ("skip", "stop", "pause", "resume") and (s["cur"] or s["loader"]):
            await ask_vote(bot, cid, key)
        else:
            await bot.send_message(cid, "❌ Ye sirf group admin kar sakte hain")
        return
    if (name == "vcmute" and s["muted"]) or (name == "vcunmute" and not s["muted"]):
        await bot.send_message(cid, "👍 Pehle se hi aisa hai")
        return
    try:
        text = await perform(bot, cid, key, mention(update.effective_user, msg))
        if text:
            await bot.send_message(cid, text)
    except Exception as e:
        await bot.send_message(cid, f"❌ {str(e)[:120]}")


async def cmd_seek(update, context):
    msg, cid, bot = update.effective_message, update.effective_chat.id, context.bot
    if not await is_admin(bot, cid, update.effective_user.id, msg):
        await bot.send_message(cid, "❌ Ye sirf group admin kar sakte hain")
        return
    s = st(cid)
    t = s["cur"]
    try:
        step = int(context.args[0])
    except (IndexError, ValueError):
        step = 0
    if not t or not t["dur"] or step <= 0:
        await bot.send_message(cid, "Gaana chalte waqt: /seek 30 ya /seekback 30")
        return
    if "back" in msg.text.split()[0].lower():
        step = -step
    target = max(0, min(t["dur"] - 5, int(position(s)) + step))
    try:
        await stream(cid, await download(t), t.get("video", False), seek=target, headers=t.get("headers"))
    except Exception as e:
        await bot.send_message(cid, f"❌ Seek nahi hua: {str(e)[:100]}")
        return
    s.update(start=time.time(), elapsed=target, paused=False)
    await refresh_card(cid)
    await bot.send_message(cid, f"⏩ {clock(target)} par")


async def cmd_alive(update, context):
    await context.bot.send_message(update.effective_chat.id, "✅ Music player chalu hai. /play gaane ka naam")


async def warmup():
    """Bot start hote hi assistant ready karo, taaki pehla gaana late na ho."""
    try:
        await assistant()
        await asyncio.to_thread(__import__, "yt_dlp")
        print("[MUSIC-VC] assistant ready", flush=True)
    except Exception as e:
        print(f"[MUSIC-VC] warmup: {type(e).__name__}: {e}", flush=True)


async def cmd_reload(update, context):
    chat, msg = update.effective_chat, update.effective_message
    ADMINS.pop(chat.id, None)
    await is_admin(context.bot, chat.id, update.effective_user.id, msg)
    await context.bot.send_message(chat.id, "✅ ᴀᴅᴍɪɴ ᴄᴀᴄʜᴇ ʀᴇғʀᴇsʜᴇᴅ")


async def cmd_refresh(update, context):
    cid = update.effective_chat.id
    s = st(cid)
    if not s["cur"]:
        await context.bot.send_message(cid, "Abhi kuch nahi baj raha")
        return
    await refresh_card(cid, full=True)
    await context.bot.send_message(cid, "🔄 Card refresh ho gaya")


async def cmd_restart(update, context):
    if update.effective_user.id not in M.ADMIN_IDS:
        await update.effective_message.reply_text("❌ Restart sirf bot owner kar sakta hai")
        return
    await update.effective_message.reply_text("🔄 Bot restart ho raha hai, 10-30 second ruko...")
    for cid in list(S):
        await stop(cid)

    async def later():
        await asyncio.sleep(3)
        if M._self_restart("owner /restart") is False:
            await update.effective_message.reply_text("⚠️ Restart limit (15 min me 5) ya AUTO_RESTART=0.")

    asyncio.create_task(later())


async def on_button(update, context):
    q = update.callback_query
    chat, key = q.message.chat, q.data[3:]
    if key == "help":
        await q.answer()
        await context.bot.send_message(chat.id, HELP, parse_mode="HTML")
        raise ApplicationHandlerStop
    if key == "time":
        await q.answer()
        return
    bot, uid = context.bot, q.from_user.id
    admin = key == "queue" or await is_admin(bot, chat.id, uid)
    if key.startswith("vote:"):
        key = key[5:]
        v = VOTES.get((chat.id, key))
        if not v or v["gen"] != st(chat.id)["gen"] or time.time() - v["at"] > 180:
            await q.answer("Ye voting khatam ho chuki hai", show_alert=True)
            raise ApplicationHandlerStop
        if not admin:
            if uid in v["users"]:
                await q.answer("Aapka vote pehle hi lag chuka hai", show_alert=True)
                raise ApplicationHandlerStop
            v["users"].add(uid)
            if len(v["users"]) < VOTES_NEEDED:
                await q.answer("✅ Vote lag gaya")
                try:
                    await q.edit_message_reply_markup(reply_markup=vote_kb(key, len(v["users"])))
                except Exception:
                    pass
                raise ApplicationHandlerStop
        VOTES.pop((chat.id, key), None)
        await q.answer("✅ Ho raha hai")
        try:
            await q.message.delete()
        except Exception:
            pass
        await perform(bot, chat.id, key, mention(q.from_user) if admin else "ᴠᴏᴛɪɴɢ")
        raise ApplicationHandlerStop
    if not admin:
        if key in ("skip", "stop", "pause", "resume") and (st(chat.id)["cur"] or st(chat.id).get("loader")):
            await q.answer("Admin nahi ho, voting shuru")
            await ask_vote(bot, chat.id, key)
        else:
            await q.answer("ᴀᴅᴍɪɴ ʀɪɢʜᴛs ɴᴇᴇᴅᴇᴅ", show_alert=True)
        raise ApplicationHandlerStop
    try:
        if key == "close":
            await q.answer()
            await q.message.delete()
            return
        if key.startswith("now:"):
            s = st(chat.id)
            t = next((x for x in s["q"] if x.get("qid") == key[4:]), None)
            if not t:
                await q.answer("Ye gaana queue me nahi hai", show_alert=True)
                return
            s["bot"] = s["bot"] or bot
            await q.answer("▶️ Play ho raha hai")
            try:
                await download(t)                # tab tak purana gaana bajta rahega
            except Exception:
                pass
            if t not in s["q"]:
                return
            s["q"].remove(t)
            s["q"].insert(0, t)
            if s["lock"].locked():
                cancel_loading(s)
            else:
                await advance(chat.id)
            return
        if key in ("unban", "join"):
            await assistant()
            if key == "unban":
                await context.bot.unban_chat_member(chat.id, A["me"].id, only_if_banned=True)
            await ensure_joined(context.bot, await context.bot.get_chat(chat.id))
            await q.answer("✅ Ho gaya")
            await q.edit_message_text("✅ Assistant group me aa gaya. Ab /play karo.")
            return
        s = st(chat.id)
        s["bot"] = s["bot"] or context.bot
        if key in ("skip", "stop"):
            await q.answer()
            await perform(bot, chat.id, key, mention(q.from_user))
            return
        await q.answer((await control(chat.id, key))[:190], show_alert=key == "queue")
    except Exception as e:
        print(f"[MUSIC-VC] button: {type(e).__name__}: {e}")
        try:
            await q.answer("❌ Nahi ho paya. Bot ki permissions check karo.", show_alert=True)
        except Exception:
            pass


async def on_added(update, context):
    cm = update.my_chat_member
    if cm.chat.type not in GROUPS:
        return
    if str(cm.old_chat_member.status) in ("member", "administrator") or str(cm.new_chat_member.status) not in ("member", "administrator"):
        if str(cm.new_chat_member.status) != "administrator":
            return
    try:
        await ensure_joined(context.bot, cm.chat)
    except Exception as e:
        print(f"[MUSIC-VC] auto-join: {type(e).__name__}")


async def should_answer(bot, chat_id):
    main = (M.MAIN_APP.get("app") or None)
    main = main.bot if main else None
    if main and bot.id != main.id:
        at, inside = MAIN_IN.get(chat_id, (0, False))
        if time.time() - at > 60:
            try:
                m = await main.get_chat_member(chat_id, main.id)
                inside = str(m.status) not in ("left", "kicked")
            except Exception:
                inside = False
            MAIN_IN[chat_id] = (time.time(), inside)
        if inside:
            return False
    s = st(chat_id)
    if s["cur"] and s["bot"] and s["bot"].id != bot.id and not (main and bot.id == main.id):
        return False
    return True


def only_group(fn):
    async def run(update, context):
        if update.effective_chat and update.effective_chat.type not in GROUPS:
            return
        if not await should_answer(context.bot, update.effective_chat.id):
            return
        if not claim(update.effective_message):
            return
        return await fn(update, context)
    return run


def setup(app, main_module):
    global M
    M = main_module
    for cmd, handler in (
        ("play", cmd_play), ("vplay", cmd_play), ("playforce", cmd_play), ("vplayforce", cmd_play),
        ("seek", cmd_seek), ("seekback", cmd_seek), ("alive", cmd_alive),
        ("skip", cmd_control), ("next", cmd_control), ("stop", cmd_control), ("end", cmd_control),
        ("pause", cmd_control), ("resume", cmd_control),
        ("vcmute", cmd_control), ("vcunmute", cmd_control),
        ("autoplay", cmd_control), ("queue", cmd_control),
        ("loop", cmd_control), ("shuffle", cmd_control), ("clean", cmd_control),
        ("volume", cmd_volume), ("music", cmd_musicmenu), ("song", cmd_musicmenu),
        ("reload", cmd_reload), ("refresh", cmd_refresh), ("restart", cmd_restart),
    ):
        app.add_handler(CommandHandler(cmd, only_group(handler)), group=-1)
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^mp:"), group=-1)
    app.add_handler(ChatMemberHandler(on_added, ChatMemberHandler.MY_CHAT_MEMBER), group=-1)
    print("[MUSIC-VC] setup OK — skip/autoplay/network fixes loaded", flush=True)
