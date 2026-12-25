# ARU Chatbot — Telegram Bot (Music + VC + Clones)

All-in-one Telegram bot: music search/download, group voice chat, clone bots, AI chat, tools.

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
3. Env: `BOT_TOKEN` (+ `TG_API_ID`, `TG_API_HASH`, `MUSIC_API_KEY`, …).
4. Deploy. Health: `/health`. Data disk: `/data` (paid plan).

## Environment
| Variable | Required | Description |
|---|---|---|
| `BOT_TOKEN` | ✅ | BotFather token |
| `MUSIC_API_KEY` | recommended | [alonexraj free key](https://api.alonexraj.shop/account) — comma se multiple |
| `TG_API_ID` / `TG_API_HASH` | VC / userbot | my.telegram.org |
| `ASSISTANT_SESSION` | VC | Telethon string session |
| `DATA_DIR` | — | DB path (Render: `/data`) |
| `MISSTU_API_KEY` / `GEMINI_KEYS` | — | AI chat |
| `SESSION_SITE_URL` | — | Public URL (Render auto) |

## Music tips
- Search: `/music Kesariya` ya `/play Kesariya Arijit Singh`
- Agar **“Ye gaana nahi mila”** aaye → **naam + singer** likho (zyada accurate results).
- Key invalid / 403 → nayi free key generate karke `MUSIC_API_KEY` set + restart.

## Files
- `main.py` — main bot + web + music download
- `music_vc.py` — group VC player (`/play`, queue, autoplay)
- `Dockerfile` / `render.yaml` / `Procfile` — deploy helpers
