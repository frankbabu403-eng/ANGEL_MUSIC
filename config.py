# ═══════════════════════════════════════════════════════════
#        🎵 Aɴɢᴇʟ Mᴜsɪᴄ 🎵
#   Dᴇᴠʟᴏᴘᴇʀ : @OFFLINE_HACKER_FRANK | Telegram
# ═══════════════════════════════════════════════════════════
"""
Central configuration — loads from environment variables / .env
"""

import os
from os import getenv

from dotenv import load_dotenv
from pyrogram import filters

load_dotenv()

# ── Required ──────────────────────────────────────────────
API_ID = int(getenv("API_ID") or getenv("TG_API_ID", "0"))
API_HASH = getenv("API_HASH") or getenv("TG_API_HASH", "")
BOT_TOKEN = getenv("BOT_TOKEN", "")
MONGO_DB_URI = getenv("MONGO_DB_URI") or getenv("MONGO_URL", "")
OWNER_ID = int(getenv("OWNER_ID", "0") or "0")

# Assistant string sessions (Pyrogram)
STRING1 = getenv("STRING_SESSION") or getenv("STRING1") or getenv("ASSISTANT_SESSION") or None
STRING2 = getenv("STRING_SESSION2") or getenv("STRING2") or None
STRING3 = getenv("STRING_SESSION3") or getenv("STRING3") or None
STRING4 = getenv("STRING_SESSION4") or getenv("STRING4") or None
STRING5 = getenv("STRING_SESSION5") or getenv("STRING5") or None

# ── Owner / Bot info ──────────────────────────────────────
OWNER_NAME = getenv("OWNER_NAME", "Owner")
OWNER_USERNAME = getenv("OWNER_USERNAME", "OFFLINE_HACKER_FRANK")
BOT_NAME = getenv("BOT_NAME", "Angel Music Bot")
BOT_USERNAME = getenv("BOT_USERNAME", "")

# ── Optional ──────────────────────────────────────────────
LOGGER_ID = int(getenv("LOGGER_ID", "0") or "0")
DURATION_LIMIT = int(getenv("DURATION_LIMIT", "300") or "300")
SUPPORT_CHANNEL = getenv("SUPPORT_CHANNEL", "https://t.me/OFFLINE_HACKER_FRANK")
SUPPORT_CHAT = getenv("SUPPORT_CHAT", "https://t.me/OFFLINE_HACKER_FRANK")

# Spotify (optional)
SPOTIFY_CLIENT_ID = getenv("SPOTIFY_CLIENT_ID", "")
SPOTIFY_CLIENT_SECRET = getenv("SPOTIFY_CLIENT_SECRET", "")

# YouTube / cookies / custom API
COOKIE_URL = getenv("COOKIE_URL", "")
RUHI_API_KEY = (getenv("RUHI_API_KEY") or getenv("RITESH_API_KEY") or getenv("MUSIC_API_KEY") or getenv("YT_API_KEY") or "")
PRIMARY_API_URL = (getenv("PRIMARY_API_URL") or getenv("RITESH_API") or getenv("RITESH_API_URL") or "")
FALLBACK_API_URL = getenv("FALLBACK_API_URL", "")

# Heroku (optional)
HEROKU_APP_NAME = getenv("HEROKU_APP_NAME", "")
HEROKU_API_KEY = getenv("HEROKU_API_KEY", "")

# Git / upstream (optional)
UPSTREAM_REPO = getenv("UPSTREAM_REPO", "")
GIT_TOKEN = getenv("GIT_TOKEN", "")

# Image URLs used by stream messages
STREAM_IMG_URL = getenv(
    "STREAM_IMG_URL",
    "https://telegra.ph/file/2f7debf856691bd03c3d8.jpg",
)
SOUNCLOUD_IMG_URL = getenv(
    "SOUNCLOUD_IMG_URL",
    "https://telegra.ph/file/2f7debf856691bd03c3d8.jpg",
)
TELEGRAM_AUDIO_URL = getenv(
    "TELEGRAM_AUDIO_URL",
    "https://telegra.ph/file/2f7debf856691bd03c3d8.jpg",
)
TELEGRAM_VIDEO_URL = getenv(
    "TELEGRAM_VIDEO_URL",
    "https://telegra.ph/file/2f7debf856691bd03c3d8.jpg",
)

# ── Runtime state (must exist for imports) ────────────────
BANNED_USERS = filters.user()
adminlist = {}
lyrical = {}
confirmer = {}
votemode = {}

# ═══════════════════════════════════════════════════════════
#         🎵 Aɴɢᴇʟ Mᴜsɪᴄ 🎵
# ═══════════════════════════════════════════════════════════
