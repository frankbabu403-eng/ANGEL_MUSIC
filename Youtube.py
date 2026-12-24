# ═══════════════════════════════════════════════════════════
#        🎵 Aɴɢᴇʟ Mᴜsɪᴄ 🎵
#   Dᴇᴠʟᴏᴘᴇʀ : @OFFLINE_HACKER_FRANK | Telegram
# ═══════════════════════════════════════════════════════════

import asyncio
import contextlib
import json
import os
import re
import time
import unicodedata
from difflib import SequenceMatcher
import aiofiles
import aiohttp
import shutil
from typing import Dict, List, Optional, Tuple, Union
from urllib.parse import urlparse

import yt_dlp
from pyrogram.enums import MessageEntityType
from pyrogram.types import Message
from py_yt import VideosSearch

from RUHIMUSIC.utils.cookie_handler import COOKIE_PATH
from RUHIMUSIC.utils.database import is_on_off
from RUHIMUSIC.utils.downloader import download_audio_concurrent, yt_dlp_download
from RUHIMUSIC.utils.errors import capture_internal_err
from RUHIMUSIC.utils.formatters import time_to_seconds
from RUHIMUSIC.utils.tuning import (
    YTDLP_TIMEOUT,
    YOUTUBE_META_MAX,
    YOUTUBE_META_TTL,
)
from RUHIMUSIC import LOGGER
from config import RUHI_API_KEY, PRIMARY_API_URL, FALLBACK_API_URL

_module_logger = LOGGER(__name__)

_cache: Dict[str, Tuple[float, List[Dict]]] = {}
_cache_lock = asyncio.Lock()
_formats_cache: Dict[str, Tuple[float, List[Dict], str]] = {}
_formats_lock = asyncio.Lock()

# ============ API CONFIGURATION ============
# RUHI_API_KEY, PRIMARY_API_URL, and FALLBACK_API_URL are now loaded from config.py / .env

# API URLs loaded status
PRIMARY_API_LOADED = False
FALLBACK_API_LOADED = False

# ============ RATE LIMITING (async â€” does NOT block the event loop) ============
_request_timestamps = []
_RATE_LIMIT_WINDOW = 60
_MAX_REQUESTS_PER_WINDOW = 10
_rate_limit_lock = asyncio.Lock()

async def _check_rate_limit_async():
    """Non-blocking async rate-limit guard (replaces the old blocking time.sleep)."""
    global _request_timestamps
    async with _rate_limit_lock:
        now = time.time()
        _request_timestamps = [ts for ts in _request_timestamps if now - ts < _RATE_LIMIT_WINDOW]
        if len(_request_timestamps) >= _MAX_REQUESTS_PER_WINDOW:
            sleep_time = _RATE_LIMIT_WINDOW - (now - _request_timestamps[0])
            if sleep_time > 0:
                await asyncio.sleep(sleep_time)
            _request_timestamps = []
        _request_timestamps.append(time.time())


# â”€â”€ Shared persistent HTTP session for all API calls â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
_yt_session: aiohttp.ClientSession = None
_yt_session_lock = asyncio.Lock()

async def _get_yt_session() -> aiohttp.ClientSession:
    global _yt_session
    if _yt_session and not _yt_session.closed:
        return _yt_session
    async with _yt_session_lock:
        if _yt_session and not _yt_session.closed:
            return _yt_session
        connector = aiohttp.TCPConnector(limit=32, ttl_dns_cache=300, enable_cleanup_closed=True)
        timeout = aiohttp.ClientTimeout(total=300, sock_connect=10, sock_read=60)
        _yt_session = aiohttp.ClientSession(connector=connector, timeout=timeout)
        return _yt_session


async def load_apis():
    """Load and verify APIs with clear logging."""
    global PRIMARY_API_LOADED, FALLBACK_API_LOADED
    logger = LOGGER("RUHIMUSIC.platforms.Youtube.py")

    logger.info("┌──────────────────────────────────────────────┐")
    logger.info("│       🔍 YOUTUBE API STATUS CHECK            │")
    logger.info("└──────────────────────────────────────────────┘")

    if PRIMARY_API_URL:
        try:
            start_t = time.time()
            session = await _get_yt_session()
            async with session.get(f"{PRIMARY_API_URL}/", timeout=aiohttp.ClientTimeout(total=8)) as response:
                latency = round((time.time() - start_t) * 1000)
                if response.status == 200:
                    PRIMARY_API_LOADED = True
                    logger.info(f"✅ PRIMARY API Online [{latency}ms]: {PRIMARY_API_URL}")
                else:
                    logger.warning(f"⚠️ PRIMARY API Error [Status {response.status}]: {PRIMARY_API_URL}")
        except Exception as e:
            logger.warning(f"❌ PRIMARY API Unreachable ({PRIMARY_API_URL}): {e}")
    else:
        logger.info("ℹ️ PRIMARY API: Not Configured")

    if FALLBACK_API_URL:
        try:
            start_t = time.time()
            session = await _get_yt_session()
            async with session.get(f"{FALLBACK_API_URL}/", timeout=aiohttp.ClientTimeout(total=8)) as response:
                latency = round((time.time() - start_t) * 1000)
                if response.status == 200:
                    FALLBACK_API_LOADED = True
                    logger.info(f"✅ FALLBACK API Online [{latency}ms]: {FALLBACK_API_URL}")
                else:
                    logger.warning(f"⚠️ FALLBACK API Error [Status {response.status}]: {FALLBACK_API_URL}")
        except Exception as e:
            logger.warning(f"❌ FALLBACK API Unreachable ({FALLBACK_API_URL}): {e}")
    else:
        logger.info("ℹ️ FALLBACK API: Not Configured")

    key_display = "Configured" if RUHI_API_KEY else "Not Set"
    logger.info(f"🔑 API Key: {key_display}")
    logger.info("────────────────────────────────────────────────")

    return PRIMARY_API_LOADED, FALLBACK_API_LOADED

# Initialize APIs on startup
try:
    loop = asyncio.get_event_loop()
    if loop.is_running():
        asyncio.create_task(load_apis())
    else:
        loop.run_until_complete(load_apis())
except RuntimeError:
    pass

def _cookiefile_path() -> Optional[str]:
    path = str(COOKIE_PATH)
    try:
        if path and os.path.exists(path) and os.path.getsize(path) > 0:
            return path
    except Exception:
        pass
    return None

def _cookies_args() -> List[str]:
    p = _cookiefile_path()
    return ["--cookies", p] if p else []

async def _exec_proc(*args: str) -> Tuple[bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        return await asyncio.wait_for(proc.communicate(), timeout=YTDLP_TIMEOUT)
    except asyncio.TimeoutError:
        with contextlib.suppress(asyncio.CancelledError, Exception):
            proc.kill()
        return b"", b"timeout"

# Legacy sync alias removed â€” use _check_rate_limit_async() everywhere

# ============ API 1: PRIMARY RUHI API (DIRECT DOWNLOAD) ============
async def download_song_primary_api(link: str) -> str:
    """Primary Ruhi API - Direct download with API key (shared session, 1 MB chunks)."""
    if not PRIMARY_API_URL:
        return None
    video_id = link.split('v=')[-1].split('&')[0] if 'v=' in link else link
    if not video_id or len(video_id) < 3:
        return None

    DOWNLOAD_DIR = "downloads"
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    file_path = os.path.join(DOWNLOAD_DIR, f"{video_id}.mp3")

    if os.path.exists(file_path) and os.path.getsize(file_path) > 0:
        return file_path

    try:
        session = await _get_yt_session()
        params = {"query": video_id, "dl_type": "audio", "api_key": RUHI_API_KEY}
        async with session.get(
            f"{PRIMARY_API_URL}/download",
            params=params,
            timeout=aiohttp.ClientTimeout(total=120),
        ) as response:
            if response.status != 200:
                _module_logger.warning(f"⚠️ Primary API audio download failed with HTTP {response.status} for {video_id}")
                return None
            async with aiofiles.open(file_path, "wb") as f:
                async for chunk in response.content.iter_chunked(1 << 20):  # 1 MB
                    await f.write(chunk)

        if os.path.exists(file_path) and os.path.getsize(file_path) > 0:
            return file_path
        return None
    except Exception as e:
        _module_logger.warning(f"⚠️ Primary API error: {e}")
        return None


async def download_video_primary_api(link: str) -> str:
    """Primary Ruhi API - Video download with API key (shared session, 1 MB chunks)."""
    if not PRIMARY_API_URL:
        return None
    video_id = link.split('v=')[-1].split('&')[0] if 'v=' in link else link
    if not video_id or len(video_id) < 3:
        return None

    DOWNLOAD_DIR = "downloads"
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    file_path = os.path.join(DOWNLOAD_DIR, f"{video_id}.mp4")

    if os.path.exists(file_path) and os.path.getsize(file_path) > 0:
        return file_path

    try:
        session = await _get_yt_session()
        params = {"query": video_id, "dl_type": "video", "api_key": RUHI_API_KEY}
        async with session.get(
            f"{PRIMARY_API_URL}/download",
            params=params,
            timeout=aiohttp.ClientTimeout(total=180),
        ) as response:
            if response.status != 200:
                _module_logger.warning(f"⚠️ Primary API video download failed with HTTP {response.status} for {video_id}")
                return None
            async with aiofiles.open(file_path, "wb") as f:
                async for chunk in response.content.iter_chunked(1 << 20):  # 1 MB
                    await f.write(chunk)

        if os.path.exists(file_path) and os.path.getsize(file_path) > 0:
            return file_path
        return None
    except Exception as e:
        _module_logger.warning(f"⚠️ Primary API video error: {e}")
        return None


# ============ API 2: LEGACY/FALLBACK API (TOKEN BASED) ============
async def download_song_fallback_api(link: str) -> str:
    """Legacy/Fallback API - Token based download (shared session, 1 MB chunks)."""
    if not FALLBACK_API_URL:
        return None
    video_id = link.split('v=')[-1].split('&')[0] if 'v=' in link else link
    if not video_id or len(video_id) < 3:
        return None

    DOWNLOAD_DIR = "downloads"
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    file_path = os.path.join(DOWNLOAD_DIR, f"{video_id}.mp3")
    if os.path.exists(file_path) and os.path.getsize(file_path) > 0:
        return file_path

    try:
        session = await _get_yt_session()
        # Step 1: get token
        async with session.get(
            f"{FALLBACK_API_URL}/download",
            params={"url": video_id, "type": "audio"},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as response:
            if response.status != 200:
                _module_logger.warning(f"⚠️ Fallback API token failed with HTTP {response.status}")
                return None
            data = await response.json()
            download_token = data.get("download_token")
            if not download_token:
                return None

        # Step 2: stream file
        async with session.get(
            f"{FALLBACK_API_URL}/stream/{video_id}?type=audio",
            headers={"X-Download-Token": download_token},
            timeout=aiohttp.ClientTimeout(total=300),
        ) as file_response:
            if file_response.status != 200:
                _module_logger.warning(f"⚠️ Fallback API stream failed with HTTP {file_response.status}")
                return None
            async with aiofiles.open(file_path, "wb") as f:
                async for chunk in file_response.content.iter_chunked(1 << 20):
                    await f.write(chunk)

        return file_path if os.path.exists(file_path) and os.path.getsize(file_path) > 0 else None
    except Exception as e:
        _module_logger.warning(f"⚠️ Fallback API error: {e}")
        return None


async def download_video_fallback_api(link: str) -> str:
    """Legacy/Fallback API - Video download with token (shared session, 1 MB chunks)."""
    if not FALLBACK_API_URL:
        return None
    video_id = link.split('v=')[-1].split('&')[0] if 'v=' in link else link
    if not video_id or len(video_id) < 3:
        return None

    DOWNLOAD_DIR = "downloads"
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    file_path = os.path.join(DOWNLOAD_DIR, f"{video_id}.mp4")
    if os.path.exists(file_path) and os.path.getsize(file_path) > 0:
        return file_path

    try:
        session = await _get_yt_session()
        # Step 1: get token
        async with session.get(
            f"{FALLBACK_API_URL}/download",
            params={"url": video_id, "type": "video"},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as response:
            if response.status != 200:
                _module_logger.warning(f"⚠️ Fallback API video token failed with HTTP {response.status}")
                return None
            data = await response.json()
            download_token = data.get("download_token")
            if not download_token:
                return None

        # Step 2: stream file
        async with session.get(
            f"{FALLBACK_API_URL}/stream/{video_id}?type=video",
            headers={"X-Download-Token": download_token},
            timeout=aiohttp.ClientTimeout(total=600),
        ) as file_response:
            if file_response.status != 200:
                _module_logger.warning(f"⚠️ Fallback API video stream failed with HTTP {file_response.status}")
                return None
            async with aiofiles.open(file_path, "wb") as f:
                async for chunk in file_response.content.iter_chunked(1 << 20):
                    await f.write(chunk)

        return file_path if os.path.exists(file_path) and os.path.getsize(file_path) > 0 else None
    except Exception as e:
        _module_logger.warning(f"⚠️ Fallback API video error: {e}")
        return None


# ============ YT-DLP FALLBACK ============
async def download_video_ytdlp(link: str) -> str:
    """Download video using yt-dlp directly"""
    video_id = link.split('v=')[-1].split('&')[0] if 'v=' in link else link

    if not video_id or len(video_id) < 3:
        return None

    DOWNLOAD_DIR = "downloads"
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    file_path = os.path.join(DOWNLOAD_DIR, f"{video_id}.mp4")

    if os.path.exists(file_path) and os.path.getsize(file_path) > 10240:
        return file_path

    await _check_rate_limit_async()

    try:
        ytdlp_opts = [
            "yt-dlp",
            *(_cookies_args()),
            "--no-warnings",
            "--geo-bypass",
            "--force-ipv4",
            "-f",
            "best[height<=?720][width<=?1280]/best",
            "-o",
            file_path,
            link
        ]
        
        stdout, stderr = await _exec_proc(*ytdlp_opts)
        
        if os.path.exists(file_path) and os.path.getsize(file_path) > 10240:
            return file_path
        else:
            alternative_formats = ["best[ext=mp4]", "best", "worst[ext=mp4]", "worst"]
            
            for fmt in alternative_formats:
                try:
                    ytdlp_opts = [
                        "yt-dlp",
                        *(_cookies_args()),
                        "--no-warnings",
                        "--geo-bypass",
                        "--force-ipv4",
                        "-f",
                        fmt,
                        "-o",
                        file_path,
                        link
                    ]
                    
                    stdout, stderr = await _exec_proc(*ytdlp_opts)
                    
                    if os.path.exists(file_path) and os.path.getsize(file_path) > 10240:
                        return file_path
                    
                    await asyncio.sleep(1)
                except Exception:
                    continue
            
            return None

    except Exception as e:
        return None


async def download_audio_ytdlp(link: str) -> str:
    """Download audio using yt-dlp directly"""
    video_id = link.split('v=')[-1].split('&')[0] if 'v=' in link else link

    if not video_id or len(video_id) < 3:
        return None

    DOWNLOAD_DIR = "downloads"
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    file_path = os.path.join(DOWNLOAD_DIR, f"{video_id}.webm")

    if os.path.exists(file_path):
        return file_path

    await _check_rate_limit_async()
    
    try:
        ytdlp_opts = [
            "yt-dlp",
            *(_cookies_args()),
            "--no-warnings",
            "--geo-bypass",
            "--force-ipv4",
            "-f",
            "bestaudio[ext=webm]/bestaudio",
            "--extract-audio",
            "--audio-format", "webm",
            "-o",
            file_path,
            link
        ]
        
        stdout, stderr = await _exec_proc(*ytdlp_opts)
        
        if os.path.exists(file_path) and os.path.getsize(file_path) > 10240:
            return file_path
        else:
            alternative_formats = ["bestaudio[ext=m4a]/bestaudio", "bestaudio/best", "worstaudio"]
            
            for fmt in alternative_formats:
                try:
                    alt_file_path = os.path.join(DOWNLOAD_DIR, f"{video_id}.webm")
                    ytdlp_opts = [
                        "yt-dlp",
                        *(_cookies_args()),
                        "--no-warnings",
                        "--geo-bypass",
                        "--force-ipv4",
                        "-f",
                        fmt,
                        "--extract-audio",
                        "--audio-format", "webm",
                        "-o",
                        alt_file_path,
                        link
                    ]
                    
                    stdout, stderr = await _exec_proc(*ytdlp_opts)
                    
                    if os.path.exists(alt_file_path) and os.path.getsize(alt_file_path) > 10240:
                        return alt_file_path
                    
                    await asyncio.sleep(1)
                except Exception:
                    continue
            
            return None

    except Exception as e:
        return None


# ============ MAIN DOWNLOAD FUNCTIONS (API1 -> API2 -> YTDLP) ============
async def download_audio(link: str) -> str:
    """
    Main audio download - Primary API -> Fallback API -> yt-dlp
    """
    # 1. TRY PRIMARY API FIRST
    _module_logger.info("🎵 Audio Download - Trying Primary API (Direct)...")
    result = await download_song_primary_api(link)
    if result:
        _module_logger.info("✅ Audio: Primary API Success")
        return result
    
    # 2. TRY FALLBACK API (TOKEN BASED)
    _module_logger.info("🔄 Audio - Primary failed, trying Fallback API (Token)...")
    result = await download_song_fallback_api(link)
    if result:
        _module_logger.info("✅ Audio: Fallback API Success")
        return result
    
    # 3. TRY YT-DLP AS LAST RESORT
    _module_logger.info("🔄 Audio - Both APIs failed, trying yt-dlp fallback...")
    result = await download_audio_ytdlp(link)
    if result:
        _module_logger.info("✅ Audio: yt-dlp Success")
        if result.endswith('.webm'):
            mp3_path = result.replace('.webm', '.mp3')
            try:
                shutil.move(result, mp3_path)
                return mp3_path
            except:
                return result
        return result
    
    _module_logger.info("❌ All audio download methods failed")
    return None



async def _make_video_from_audio(link: str) -> str:
    video_id = link.split("v=")[-1].split("&")[0] if "v=" in link else link
    os.makedirs("downloads", exist_ok=True)
    out = os.path.join("downloads", f"{video_id}_v.mp4")
    if os.path.exists(out) and os.path.getsize(out) > 10240:
        return out
    audio = os.path.join("downloads", f"{video_id}.mp3")
    thumb = os.path.join("downloads", f"{video_id}.jpg")
    try:
        async with aiohttp.ClientSession() as session:
            if not (os.path.exists(audio) and os.path.getsize(audio) > 10240):
                async with session.get(f"{PRIMARY_API_URL}/download", params={"query": video_id, "dl_type": "audio", "api_key": RUHI_API_KEY}, timeout=aiohttp.ClientTimeout(total=120)) as r:
                    if r.status != 200:
                        return None
                    async with aiofiles.open(audio, "wb") as f:
                        async for chunk in r.content.iter_chunked(1 << 20):
                            await f.write(chunk)
            async with session.get(f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg", timeout=aiohttp.ClientTimeout(total=20)) as r:
                if r.status == 200:
                    async with aiofiles.open(thumb, "wb") as f:
                        await f.write(await r.read())
    except Exception:
        return None
    if not os.path.exists(thumb) or not os.path.exists(audio):
        return None
    cmd = ["ffmpeg","-y","-loop","1","-i",thumb,"-i",audio,"-c:v","libx264","-tune","stillimage","-vf","scale=854:480,format=yuv420p","-r","5","-c:a","aac","-b:a","128k","-shortest",out]
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    await proc.wait()
    return out if os.path.exists(out) and os.path.getsize(out) > 10240 else None


async def download_video(link: str) -> str:
    """
    Main video download - Primary API -> Fallback API -> yt-dlp
    """
    # 1. TRY PRIMARY API FIRST
    _module_logger.info("🎬 Video Download - Trying Primary API (Direct)...")
    result = await download_video_primary_api(link)
    if result:
        _module_logger.info("✅ Video: Primary API Success")
        return result
    
    # 2. TRY FALLBACK API (TOKEN BASED)
    _module_logger.info("🔄 Video - Primary failed, trying Fallback API (Token)...")
    result = await download_video_fallback_api(link)
    if result:
        _module_logger.info("✅ Video: Fallback API Success")
        return result
    
    # 3. TRY YT-DLP AS LAST RESORT
    _module_logger.info("🔄 Video - Both APIs failed, trying yt-dlp fallback...")
    result = await download_video_ytdlp(link)
    if result:
        _module_logger.info("✅ Video: yt-dlp Success")
        return result
    
    _module_logger.info("Video - audio+thumbnail fallback...")
    result = await _make_video_from_audio(link)
    if result:
        return result
    _module_logger.info("All video download methods failed")
    return None



_warm_tasks = set()
def _warm_video_stream(video_id):
    """Exact video ID ka API prepare background me shuru karo.

    Kuch video par purani API pehli baar 502/der karti hai aur dusri baar
    cache se turant deti hai. Warm request wahi prepare pehle shuru kar
    deta hai; gaana kabhi dusra nahi hota, ID exact rehta hai.
    """
    if not PRIMARY_API_URL or not video_id:
        return
    async def _warm():
        for attempt in range(2):
            try:
                session = await _get_yt_session()
                async with session.get(
                    f"{PRIMARY_API_URL}/download",
                    params={"query": video_id, "dl_type": "video", "api_key": RUHI_API_KEY},
                    headers={"Range": "bytes=0-65535"},
                    timeout=aiohttp.ClientTimeout(total=25),
                ) as resp:
                    await resp.content.read(65536)
                    if resp.status in (200, 206):
                        return
            except Exception:
                pass
            await asyncio.sleep(1)
    try:
        task = asyncio.create_task(_warm())
        _warm_tasks.add(task)
        task.add_done_callback(_warm_tasks.discard)
    except Exception:
        pass

async def _api_stream_url(video_id, dl_type):
    # Instant: probe GET uncached video par API prepare (8-31s) tak atak jata tha,
    # phir fallback chain aur deri karti thi. URL turant do; ffmpeg reconnect
    # API ke 502/prepare time ko sambhal lega.
    if not PRIMARY_API_URL or not video_id:
        return None
    from urllib.parse import quote
    return f"{PRIMARY_API_URL}/download?query={quote(video_id)}&dl_type={dl_type}&api_key={RUHI_API_KEY}"

# ============ YOUTUBE API CLASS ============
# Exact-song ranking (24 Dec): purani API ka pehla result hamesha real song
# nahi hota (kesariya par lofi, chaleya par 8D, heeriye par slowed). Isliye
# API ke 10 result + zarurat par YouTube search ke channel/duration wale
# result mila kar rank karte hain. Fallback me dusra gaana kabhi nahi:
# download hamesha chune hue exact video ID ka hi hota hai.
_GENERIC_WORDS = {
    "song", "songs", "video", "official", "full", "lyrics", "lyric", "audio",
    "hd", "4k", "8k", "new", "latest", "mp3", "download", "play", "music",
}
_BAD_MARKERS = (
    ("slowed", 60), ("reverb", 60), ("lofi", 60), ("lofytrips", 60),
    ("sped up", 55), ("nightcore", 55), ("8d audio", 55), ("8d", 45),
    ("bass boosted", 50), ("cover", 45), ("remix", 45), ("dance mix", 45),
    ("club mix", 45), ("dj mix", 45), ("dj song", 35), ("mashup", 45),
    ("karaoke", 45), ("instrumental", 45), ("ringtone", 55),
    ("whatsapp status", 55), ("status video", 45), ("reaction", 50),
    ("teaser", 45), ("trailer", 40), ("visualiser", 32), ("visualizer", 32),
    ("female version", 35), ("live performance", 38), ("concert", 35),
    ("stage show", 35), ("mtv unplugged", 35), ("indian idol", 35),
    ("jukebox", 65), ("compilation", 65), ("nonstop", 65), ("non stop", 65),
    ("playlist", 55), ("best of", 55), ("top hits", 55), ("all songs", 60),
    ("old songs", 60), ("love songs", 55), ("hindi songs", 55),
    ("evergreen songs", 60), ("romantic songs", 55), ("dance performance", 40),
    ("guitar cover", 40), ("flute version", 35), ("violin version", 35),
    ("1 hour", 65), ("2 hours", 65), ("loop", 45), ("jhankar", 45),
)
_OFFICIAL_CHANNELS = (
    "t series", "sony music", "zee music", "tips official", "venus",
    "saregama", "ishtar", "wave music", "speed records", "yrf",
    "eros now", "shemaroo", "ultra music", "times music", "hamaarbhojpuri",
    "global music junction", "saregama music", "sony music india",
)

def _norm_text(value) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())

def _channel_name(r) -> str:
    channel = r.get("channel") or r.get("author") or ""
    if isinstance(channel, dict):
        channel = channel.get("name") or ""
    return str(channel or "")

def _token_match(token: str, title_tokens) -> bool:
    if token in title_tokens:
        return True
    if len(token) < 4:
        return False
    for other in title_tokens:
        if len(other) < 4:
            continue
        if other.startswith(token) or token.startswith(other):
            return True
        if SequenceMatcher(None, token, other).ratio() >= 0.84:
            return True
    return False

def _query_tokens(query: str):
    tokens = [w for w in _norm_text(query).split() if len(w) > 1]
    meaningful = [w for w in tokens if w not in _GENERIC_WORDS]
    return meaningful or tokens

def _bad_marker_hit(query: str, title: str):
    q = _norm_text(query)
    t = _norm_text(title)
    hits = []
    for marker, penalty in _BAD_MARKERS:
        if marker in t and marker not in q:
            hits.append((marker, penalty))
    return hits

def _views_count(r) -> int:
    raw = r.get("viewCount") or r.get("views") or 0
    if isinstance(raw, dict):
        raw = raw.get("text") or raw.get("short") or 0
    digits = re.sub(r"[^0-9]", "", str(raw))
    return int(digits) if digits else 0

def _score_result(query, r, rank=0):
    q = _norm_text(query)
    t = _norm_text(r.get("title") or "")
    channel = _norm_text(_channel_name(r))
    qt = _query_tokens(query)
    tt = t.split()
    score = 0.0
    if q and q in t:
        phrase_at = len(t[:t.index(q)].split())
        score += 55 if phrase_at <= 2 else (35 if phrase_at <= 5 else 18)
    if q and t.startswith(q):
        score += 18
    elif qt and tt and _token_match(qt[0], tt[:3]):
        score += 8
    if qt:
        matched = sum(1 for w in qt if _token_match(w, tt))
        coverage = matched / len(qt)
        score += 50 * coverage
        score -= 40 * (1 - coverage)
        # Query ke shabd title me lagatar aayein to exact gaana zyada pakka.
        best_run = run = 0
        title_text = " " + " ".join(tt) + " "
        for size in range(len(qt), 0, -1):
            if any(" " + " ".join(qt[i:i+size]) + " " in title_text for i in range(len(qt)-size+1)):
                best_run = size
                break
        score += min(best_run * 12, 48)
        if channel and any(_token_match(w, channel.split()) for w in qt):
            score += 10
    if any(name in channel for name in _OFFICIAL_CHANNELS):
        score += 70
    if "vevo" in channel:
        score += 35
    if "official" in channel:
        score += 15
    if any(w in channel for w in ("collection", "lyrics", "lofi", "status", "dj ", "remix")):
        score -= 25
    views = _views_count(r)
    if views >= 100_000_000:
        score += 30
    elif views >= 10_000_000:
        score += 24
    elif views >= 1_000_000:
        score += 17
    elif views >= 100_000:
        score += 10
    elif views >= 10_000:
        score += 4
    if "official" in t:
        score += 14
    if "film version" in t:
        score += 16
    if "full song" in t:
        score += 18
    if "full video" in t:
        score += 10
    if "official song" in t or "official video" in t:
        score += 10
    if "video song" in t or "music video" in t:
        score += 8
    if "lyrical video" in t or "lyric video" in t:
        score += 3
    elif "lyrics" in t and "lyrics" not in q:
        score -= 4
    for _marker, penalty in _bad_marker_hit(query, r.get("title") or ""):
        score -= penalty
    try:
        dur = int(time_to_seconds(r.get("duration"))) if r.get("duration") else 0
    except Exception:
        dur = 0
    if dur > 900:
        score -= 85
    elif dur > 600:
        score -= 55
    elif dur > 480:
        score -= 25
    elif 0 < dur < 75:
        score -= 35
    elif 0 < dur < 105:
        score -= 12
    elif 150 <= dur <= 330:
        score += 10
    elif 120 <= dur <= 420:
        score += 6
    elif 420 < dur <= 480:
        score -= 5
    score -= min(rank, 10) * 1.5
    return score

def _rank_results(query, results):
    ranked = []
    for idx, r in enumerate(results or []):
        if not r or not r.get("id"):
            continue
        item = dict(r)
        item["_score"] = _score_result(query, item, idx)
        ranked.append(item)
    ranked.sort(key=lambda x: x["_score"], reverse=True)
    q = _norm_text(query)
    if not any(w in q for w in ("jukebox", "compilation", "nonstop", "playlist", "long", "hour")):
        singles = []
        for item in ranked:
            try:
                dur = int(time_to_seconds(item.get("duration"))) if item.get("duration") else 0
            except Exception:
                dur = 0
            if dur and dur > 600:
                continue
            if any(m in _norm_text(item.get("title") or "") for m in ("jukebox", "compilation", "nonstop", "non stop")):
                continue
            singles.append(item)
        if singles:
            return singles
    return ranked

def _is_strong(query, ranked) -> bool:
    if not ranked:
        return False
    top = ranked[0]
    if _bad_marker_hit(query, top.get("title") or ""):
        return False
    qt = _query_tokens(query)
    tt = _norm_text(top.get("title") or "").split()
    coverage = (sum(1 for w in qt if _token_match(w, tt)) / len(qt)) if qt else 0
    try:
        dur = int(time_to_seconds(top.get("duration"))) if top.get("duration") else 0
    except Exception:
        dur = 0
    margin = top["_score"] - ranked[1]["_score"] if len(ranked) > 1 else 99
    return top["_score"] >= 105 and coverage >= 0.8 and margin >= 10 and (dur == 0 or 90 <= dur <= 600)

def _extract_video_id(value):
    text = str(value or "").strip()
    match = re.search(r"(?:youtube\.com/(?:watch\?v=|shorts/|live/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})", text)
    if match:
        return match.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", text):
        return text
    return None

async def _api_search(query, limit=10):
    if not PRIMARY_API_URL:
        return []
    try:
        session = await _get_yt_session()
        async with session.get(
            f"{PRIMARY_API_URL}/search",
            params={"q": query, "limit": limit, "api_key": RUHI_API_KEY},
            timeout=aiohttp.ClientTimeout(total=6),
        ) as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
        out = []
        for r in data.get("result", []):
            out.append({
                "id": r.get("id"), "title": r.get("title"),
                "duration": r.get("duration"),
                "thumbnails": [{"url": r.get("thumbnail") or ""}],
                "link": r.get("link"), "channel": r.get("channel") or r.get("author") or "",
            })
        return [r for r in out if r["id"]]
    except Exception:
        return []

async def _yt_search(query, limit=10):
    try:
        data = await VideosSearch(query, limit=limit).next()
        out = []
        for r in data.get("result", []):
            if not r.get("id"):
                continue
            out.append({
                "id": r.get("id"), "title": r.get("title"),
                "duration": r.get("duration"),
                "thumbnails": r.get("thumbnails") or [{"url": ""}],
                "link": r.get("link"), "channel": _channel_name(r), "viewCount": r.get("viewCount"),
            })
        return out
    except Exception:
        return []

def _merge_results(*groups):
    merged = {}
    order = []
    for group in groups:
        for r in group or []:
            vid = r.get("id")
            if not vid:
                continue
            if vid not in merged:
                merged[vid] = dict(r)
                order.append(vid)
            else:
                old = merged[vid]
                for key in ("title", "duration", "link", "channel", "viewCount"):
                    if not old.get(key) and r.get(key):
                        old[key] = r[key]
                if r.get("channel"):
                    old["channel"] = r["channel"]
                if r.get("duration"):
                    old["duration"] = r["duration"]
                if r.get("viewCount"):
                    old["viewCount"] = r["viewCount"]
                if r.get("thumbnails"):
                    old["thumbnails"] = r["thumbnails"]
    return [merged[vid] for vid in order]

async def _search_ranked(query, limit=10):
    exact_id = _extract_video_id(query)
    if exact_id:
        api = await _api_search(exact_id, 5)
        exact = [r for r in api if r.get("id") == exact_id]
        if not exact:
            yt = await _yt_search(exact_id, 5)
            exact = [r for r in yt if r.get("id") == exact_id]
        return exact[:1]
    started = time.time()
    api_task = asyncio.create_task(_api_search(query, limit))
    yt_task = asyncio.create_task(_yt_search(query, limit))
    api = await api_task
    ranked = _rank_results(query, api)
    if _is_strong(query, ranked):
        yt_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await yt_task
        return ranked[:limit]
    remaining = (4.0 if not api else 1.15) - (time.time() - started)
    yt = []
    if remaining > 0:
        try:
            yt = await asyncio.wait_for(yt_task, timeout=remaining)
        except Exception:
            yt_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await yt_task
    else:
        yt_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await yt_task
    ranked = _rank_results(query, _merge_results(api, yt))
    # Generic query par pool me sirf lambi compilation ho to ek real single
    # song ke liye variant search; dusra gaana nahi, wahi type ka gaana.
    top_dur = 0
    if ranked:
        try:
            top_dur = int(time_to_seconds(ranked[0].get("duration"))) if ranked[0].get("duration") else 0
        except Exception:
            top_dur = 0
    if not ranked or top_dur > 600 or ranked[0]["_score"] < 0:
        variant = f"{query} official video song"
        v_api, v_yt = await asyncio.gather(
            _api_search(variant, limit), _yt_search(variant, limit),
            return_exceptions=True,
        )
        extra = []
        for part in (v_api, v_yt):
            if isinstance(part, list):
                extra.extend(part)
        if extra:
            ranked = _rank_results(query, _merge_results(api, yt, extra))
    return ranked[:limit]

@capture_internal_err
async def cached_youtube_search(query: str) -> List[Dict]:
    key = "q2:" + " ".join(str(query).lower().split())
    now = time.time()
    async with _cache_lock:
        if key in _cache:
            ts, val = _cache[key]
            if now - ts < YOUTUBE_META_TTL:
                return val
            _cache.pop(key, None)
        if len(_cache) > YOUTUBE_META_MAX:
            _cache.clear()
    t0 = time.time()
    result = await _search_ranked(query, 10)
    if result:
        _module_logger.info(
            f"[SPEED] search {time.time()-t0:.2f}s top={result[0].get('title','')[:60]}"
        )
        async with _cache_lock:
            _cache[key] = (now, result)
    return result

@capture_internal_err
async def youtube_search_multi(query: str, limit: int = 8) -> List[Dict]:
    """Autoplay pool bhi exact-ranked; cover/remix/lofi peeche rahenge."""
    return await _search_ranked(query, max(limit, 10))

async def shell_cmd(cmd):
    proc = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, errorz = await proc.communicate()
    if errorz:
        if "unavailable videos are hidden" in (errorz.decode("utf-8")).lower():
            return out.decode("utf-8")
        else:
            return errorz.decode("utf-8")
    return out.decode("utf-8")

class YouTubeAPI:
    def __init__(self) -> None:
        self.base_url = "https://www.youtube.com/watch?v="
        self.playlist_url = "https://youtube.com/playlist?list="
        self.status = "https://www.youtube.com/oembed?url="
        self._url_pattern = re.compile(r"(?:youtube\.com|youtu\.be)")
        self.reg = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

    def _prepare_link(self, link: str, videoid: Union[str, bool, None] = None) -> str:
        if isinstance(videoid, str) and videoid.strip():
            link = self.base_url + videoid.strip()
        if "youtu.be" in link:
            link = self.base_url + link.split("/")[-1].split("?")[0]
        elif "youtube.com/shorts/" in link or "youtube.com/live/" in link:
            link = self.base_url + link.split("/")[-1].split("?")[0]
        return link.split("&")[0]

    @capture_internal_err
    async def url(self, message: Message) -> Optional[str]:
        msgs = [message] + ([message.reply_to_message] if message.reply_to_message else [])
        for msg in msgs:
            text = msg.text or msg.caption or ""
            entities = msg.entities or msg.caption_entities or []
            for ent in entities:
                if ent.type == MessageEntityType.URL:
                    url = text[ent.offset : ent.offset + ent.length]
                    if self._url_pattern.search(url):
                        return url
                if ent.type == MessageEntityType.TEXT_LINK:
                    url = ent.url
                    if self._url_pattern.search(url):
                        return url
        return None

    @capture_internal_err
    async def exists(self, link: str, videoid: Union[str, bool, None] = None) -> bool:
        return bool(self._url_pattern.search(self._prepare_link(link, videoid)))

    @capture_internal_err
    async def _fetch_video_info(self, query: str, *, use_cache: bool = True) -> Optional[Dict]:
        q = self._prepare_link(query)
        res = await cached_youtube_search(q)
        return res[0] if res else None

    @capture_internal_err
    async def is_live(self, link: str) -> bool:
        await _check_rate_limit_async()
        prepared = self._prepare_link(link)
        stdout, _ = await _exec_proc("yt-dlp", *(_cookies_args()), "--dump-json", prepared)
        if not stdout:
            return False
        try:
            info = json.loads(stdout.decode())
            return bool(info.get("is_live"))
        except json.JSONDecodeError:
            return False

    @capture_internal_err
    async def details(self, link: str, videoid: Union[str, bool, None] = None) -> Tuple[str, Optional[str], int, str, str]:
        info = await self._fetch_video_info(self._prepare_link(link, videoid))
        if not info:
            raise ValueError("Video not found")
        dt = info.get("duration")
        ds = int(time_to_seconds(dt)) if dt else 0
        thumb = (info.get("thumbnail") or info.get("thumbnails", [{}])[0].get("url", "")).split("?")[0]
        return info.get("title", ""), dt, ds, thumb, info.get("id", "")

    @capture_internal_err
    async def title(self, link: str, videoid: Union[str, bool, None] = None) -> str:
        info = await self._fetch_video_info(self._prepare_link(link, videoid))
        return info.get("title", "") if info else ""

    @capture_internal_err
    async def duration(self, link: str, videoid: Union[str, bool, None] = None) -> Optional[str]:
        info = await self._fetch_video_info(self._prepare_link(link, videoid))
        return info.get("duration") if info else None

    @capture_internal_err
    async def thumbnail(self, link: str, videoid: Union[str, bool, None] = None) -> str:
        info = await self._fetch_video_info(self._prepare_link(link, videoid))
        if info:
            thumb = info.get("thumbnail") or info.get("thumbnails", [{}])[0].get("url", "")
            return thumb.split("?")[0] if thumb else ""
        return ""

    @capture_internal_err
    async def video(self, link: str, videoid: Union[str, bool, None] = None) -> Tuple[int, str]:
        link = self._prepare_link(link, videoid)
        
        try:
            downloaded_file = await download_video(link)
            if downloaded_file:
                return (1, downloaded_file)
        except Exception:
            pass
        
        await _check_rate_limit_async()
        
        ytdlp_args = [
            "yt-dlp", *(_cookies_args()), "--no-warnings", "--geo-bypass", "--force-ipv4",
            "-g", "-f", "best[height<=?720][width<=?1280]/best", link
        ]
        
        stdout, stderr = await _exec_proc(*ytdlp_args)
        
        if stdout:
            stream_url = stdout.decode().split("\n")[0]
            if stream_url and stream_url.startswith('http'):
                return (1, stream_url)
            else:
                return (0, "Invalid stream URL")
        else:
            error_msg = stderr.decode() if stderr else "Unknown error"
            if "429" in error_msg or "Too Many Requests" in error_msg:
                await asyncio.sleep(30)
                return (0, "Rate limited")
            elif "403" in error_msg:
                return await self._try_alternative_format(link)
            else:
                return (0, error_msg)

    async def _try_alternative_format(self, link: str) -> Tuple[int, str]:
        format_options = ["best[height<=480]", "best[ext=mp4]", "best", "worst"]
        for fmt in format_options:
            stdout, stderr = await _exec_proc("yt-dlp", *(_cookies_args()), "--no-warnings", "-g", "-f", fmt, link)
            if stdout:
                stream_url = stdout.decode().split("\n")[0]
                if stream_url and stream_url.startswith('http'):
                    return (1, stream_url)
            await asyncio.sleep(1)
        return (0, "All format attempts failed")

    @capture_internal_err
    async def playlist(self, link: str, limit: int, user_id, videoid: Union[str, bool, None] = None) -> List[str]:
        if videoid:
            link = self.playlist_url + str(videoid)
        link = link.split("&")[0]
        await _check_rate_limit_async()
        playlist = await shell_cmd(f"yt-dlp -i --get-id --flat-playlist --playlist-end {limit} --skip-download {link}")
        try:
            items = [key for key in playlist.split("\n") if key]
        except:
            items = []
        return items

    @capture_internal_err
    async def track(self, link: str, videoid: Union[str, bool, None] = None) -> Tuple[Dict, str]:
        try:
            info = await self._fetch_video_info(self._prepare_link(link, videoid))
            if not info:
                raise ValueError("Track not found via API")
        except Exception:
            await _check_rate_limit_async()
            prepared = self._prepare_link(link, videoid)
            stdout, _ = await _exec_proc("yt-dlp", *(_cookies_args()), "--dump-json", prepared)
            if not stdout:
                raise ValueError("Track not found (yt-dlp fallback)")
            info = json.loads(stdout.decode())
        thumb = (info.get("thumbnail") or info.get("thumbnails", [{}])[0].get("url", "")).split("?")[0]
        _dur = info.get("duration")
        if isinstance(_dur, str) and _dur:
            duration_min = _dur
        elif isinstance(_dur, (int, float)) and _dur > 0:
            _secs = int(_dur)
            duration_min = f"{_secs // 60}:{_secs % 60:02d}"
        else:
            duration_min = None
        details = {
            "title": info.get("title", ""),
            "link": info.get("webpage_url", self._prepare_link(link, videoid)),
            "vidid": info.get("id", ""),
            "duration_min": duration_min,
            "thumb": thumb,
        }
        return details, info.get("id", "")

    @capture_internal_err
    async def formats(self, link: str, videoid: Union[str, bool, None] = None) -> Tuple[List[Dict], str]:
        link = self._prepare_link(link, videoid)
        key = f"f:{link}"
        now = time.time()
        async with _formats_lock:
            cached = _formats_cache.get(key)
            if cached and now - cached[0] < YOUTUBE_META_TTL:
                return cached[1], cached[2]

        await _check_rate_limit_async()
        
        opts = {"quiet": True}
        cf = _cookiefile_path()
        if cf:
            opts["cookiefile"] = cf
        out: List[Dict] = []
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(link, download=False)
                for fmt in info.get("formats", []):
                    if "dash" in str(fmt.get("format", "")).lower():
                        continue
                    if not any(k in fmt for k in ("filesize", "filesize_approx")):
                        continue
                    if not all(k in fmt for k in ("format", "format_id", "ext", "format_note")):
                        continue
                    size = fmt.get("filesize") or fmt.get("filesize_approx")
                    if not size:
                        continue
                    out.append({
                        "format": fmt["format"],
                        "filesize": size,
                        "format_id": fmt["format_id"],
                        "ext": fmt["ext"],
                        "format_note": fmt["format_note"],
                        "yturl": link,
                    })
        except Exception:
            pass

        async with _formats_lock:
            if len(_formats_cache) > YOUTUBE_META_MAX:
                _formats_cache.clear()
            _formats_cache[key] = (now, out, link)

        return out, link

    @capture_internal_err
    async def slider(self, link: str, query_type: int, videoid: Union[str, bool, None] = None) -> Tuple[str, Optional[str], str, str]:
        results = await cached_youtube_search(link)
        if not results or query_type >= len(results):
            raise IndexError(f"Query type index {query_type} out of range (found {len(results)} results)")
        r = results[query_type]
        return (
            r.get("title", ""),
            r.get("duration"),
            r.get("thumbnails", [{}])[0].get("url", "").split("?")[0],
            r.get("id", ""),
        )

    @capture_internal_err
    async def download(
        self,
        link: str,
        mystic,
        *,
        video: Union[bool, str, None] = None,
        videoid: Union[str, bool, None] = None,
        songaudio: Union[bool, str, None] = None,
        songvideo: Union[bool, str, None] = None,
        format_id: Union[bool, str, None] = None,
        title: Union[bool, str, None] = None,
    ) -> Union[Tuple[str, Optional[bool]], Tuple[None, None]]:
        link = self._prepare_link(link, videoid)
        video_id = _extract_video_id(link) or link
        extension = ".webm" if not video else ".mp4"
        common_file_path = os.path.join("downloads", f"{video_id}{extension}")
        
        if os.path.exists(common_file_path) and os.path.getsize(common_file_path) > 10240:
            _module_logger.info("✅ Local cache")
            return common_file_path, True

        if songvideo or video:
            _warm_video_stream(video_id)
            stream_url = await _api_stream_url(video_id, "video")
            if stream_url:
                _module_logger.info("Video direct stream (own API)")
                return stream_url, None
            try:
                downloaded_file = await download_video(link)
                if downloaded_file:
                    _module_logger.info("✅ Video downloaded successfully")
                    if downloaded_file != common_file_path and downloaded_file.endswith('.mp4'):
                        try:
                            shutil.move(downloaded_file, common_file_path)
                            return common_file_path, True
                        except Exception:
                            return downloaded_file, True
                    return downloaded_file, True
            except Exception as e:
                _module_logger.info(f"❌ Video download error: {str(e)}")
            
            status, stream_url = await self.video(link)
            if status == 1:
                _module_logger.info("✅ Video stream")
                return stream_url, None
            else:
                return None, None

        else:
            stream_url = await _api_stream_url(video_id, "audio")
            if stream_url:
                _module_logger.info("Audio direct stream (own API)")
                return stream_url, None
            audio_result = await download_audio(link)
            if audio_result and os.path.exists(audio_result) and os.path.getsize(audio_result) > 10240:
                return audio_result, True
            _module_logger.info("❌ All audio download methods failed")
            return None, None

YouTube = YouTubeAPI()

# ═══════════════════════════════════════════════════════════
#         🎵 Aɴɢᴇʟ Mᴜsɪᴄ 🎵
# ═══════════════════════════════════════════════════════════
