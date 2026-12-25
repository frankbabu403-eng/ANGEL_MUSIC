# Aiko Telegram Bot (main bot + clone bots + userbot + VC)

## Local / VPS / Wispbyte
```bash
pip install -r requirements.txt     # ffmpeg bhi install ho (VC ke liye)
cp .env.example .env                # values bharo
export $(grep -v '^#' .env | xargs)
python main.py
```
Wispbyte: Startup file `main.py`, Python 3.11, Environment me `BOT_TOKEN` set karo.

## Render (Docker)
1. Is repo ko GitHub pe push karo.
2. Render -> New -> Blueprint -> repo choose (render.yaml auto padh lega).
3. Environment me `BOT_TOKEN` (+ `TG_API_ID`, `TG_API_HASH`, API keys) daalo.
4. Deploy. Health check: `/health`. Bot ka built-in web server Render ka `PORT` khud use karta hai.
5. Data (DB, userbot sessions) ke liye Disk `/data` (render.yaml me hai, paid plan). Free plan me
   disk nahi hota — restart par DB reset ho jata hai.

## Env vars
| Name | Kaam |
|---|---|
| BOT_TOKEN | Zaroori — BotFather token |
| DATA_DIR | DB/logs ka folder (Render me `/data`) |
| TG_API_ID / TG_API_HASH | Userbot / string session |
| MISSTU_API_KEY, GEMINI_KEYS | AI chat |
| MUSIC_API_KEY | Music API |
| SESSION_SITE_URL | Public URL (Render par auto `RENDER_EXTERNAL_URL`) |
