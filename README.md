# ARU / FRANK Chatbot — Telegram Bot (Music + VC + Clones)

All-in-one Telegram bot: music search/download, group voice chat, clone bots, AI chat, tools.

## Performance & Safety fixes (v2 — Dec 2026)

- **Base64 images removed** from source → `main.py` ~146 KB lighter, faster import & lower RAM.
- **Hardcoded API keys removed** (security). Use env vars only.
- Startup & memory footprint improved. Future-ready structure notes below.

## Quick start (Local / VPS)
```bash
pip install -r requirements.txt   # system me ffmpeg bhi chahiye (VC ke liye)
cp .env.example .env              # values bharo
# BOT_TOKEN zaroori; MUSIC_API_KEY recommended
export $(grep -v '^#' .env | xargs)
python main.py
```

## Render (Docker)
1. Repo GitHub pe push karo.
2. Render → New → Blueprint → `render.yaml` auto pick.
3. Env: `BOT_TOKEN` (+ `TG_API_ID`, `TG_API_HASH`, `MUSIC_API_KEY`, `RITESH_API_KEY`, …).
4. Deploy. Health: `/health`. Data disk: `/data` (paid plan).

## Environment
| Variable | Required | Description |
|---|---|---|
| `BOT_TOKEN` | ✅ | BotFather token |
| `MUSIC_API_KEY` (also accepts `RITESH_API_KEY`, `RUHI_API_KEY`, `YT_API_KEY`, `YOUTUBE_API_KEY`, `ANNIE_API_KEY`) | recommended | [alonexraj free key](https://api.alonexraj.shop/account) — comma se multiple |
| `RITESH_API_KEY` | VC / YT | riteshyt API key (no hardcoded fallback) |
| `TG_API_ID` / `TG_API_HASH` | VC / userbot | my.telegram.org |
| `ASSISTANT_SESSION` | VC | Telethon string session |
| `DATA_DIR` | — | DB path (Render: `/data`) |
| `MISSTU_API_KEY` / `GEMINI_KEYS` | — | AI chat |
| `MONGO_URL` | recommended | permanent storage (Atlas) |
| `SUPERVISOR` | — | set `0` to disable auto-restart parent |

## Music tips
- Search: `/music Kesariya` ya `/play Kesariya Arijit Singh`
- Agar **“Ye gaana nahi mila”** aaye → **naam + singer** likho (zyada accurate results).
- Key invalid / 403 → nayi free key generate karke `MUSIC_API_KEY` set + restart.

## Files
- `main.py` — main bot + web + music download (cleaned, no base64 bloat)
- `music_vc.py` — group VC player (`/play`, queue, autoplay) — key from env only
- `Dockerfile` / `render.yaml` / `Procfile` — deploy helpers
- `.env.example` — all variables documented

## Future-proof tips
1. **Never hardcode secrets** — always env / Mongo.
2. For even faster restarts on large hosts: split `main.py` later into packages (`handlers/`, `services/`, `web/`) while keeping a thin entrypoint.
3. Prefer MongoDB Atlas (`MONGO_URL`) so data survives redeploys.
4. Keep `requirements.txt` pinned ranges; let Docker layer cache do the rest.
5. Health check path is `/health` — keep it lightweight.

## Changelog (this patch)
- **music_vc.py full fix**: solid skip (loader cancel + gen lock), autoplay by user mind (Hindi/Bhojpuri/English + mood), network retries, clear admin-privilege help, no random VC leave while queue/auto still has work
- **main.py**: music search network retries (3x), clearer ChatAdminRequired message

## Changelog (previous)

- Removed ~146 KB of embedded base64 JPEG from `_WEB_HTML`
- Replaced with lightweight CSS art (same visual spirit, zero binary)
- Removed hardcoded `RITESH_API_KEY` from `music_vc.py`
- Updated `.env.example` + README
- Syntax verified clean


## v3
- Session website / Mini App hata diya (/genstring bot ke andar chalta hai; /health chalu hai)
- Naye: /loop /shuffle /clean, volume aur mute buttons, neon Now Playing card
- Fix: double skip, pause ke baad progress bar, audio/video cache, clone command, /music DM, env names
