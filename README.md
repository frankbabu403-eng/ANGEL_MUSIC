# 🎵 Angel Music Bot — Full Features + Multi-Hosting Ready

Full-featured Telegram Music Bot (Pyrogram + PyTgCalls) with voice chat support, multi-language, Spotify/YouTube/SoundCloud, admin tools, and more.

**Supports:** Render • Heroku • Railway • VPS • Docker • Fly.io • Any platform that provides `PORT`

---

## ✅ What is included / fixed

- Full Angel / Ruhi Music feature set (play, queue, seek, playlist, VC, admin, tools, couples, AI helpers, 15+ languages)
- `Dockerfile` (VPS / Railway / Docker / Fly)
- `Procfile` (Heroku)
- `render.yaml` (Render one-click / Blueprint)
- `.env.example` (all important keys)
- Flask keep-alive + `/health` endpoint (Render/Heroku free-tier friendly)
- Port binding from `$PORT` environment variable
- Auto cookie fetch, supervisor-friendly process, error-tolerant plugin loading

---

## 🔑 Required Environment Variables

| Key | Required | Description |
|-----|----------|-------------|
| `BOT_TOKEN` | Yes | From @BotFather |
| `API_ID` | Yes | from my.telegram.org |
| `API_HASH` | Yes | from my.telegram.org |
| `STRING_SESSION` | Yes | Pyrogram string session (assistant account) |
| `MONGO_DB_URI` | Yes | MongoDB connection string |
| `OWNER_ID` | Yes | Your Telegram user ID |

Optional: `OWNER_NAME`, `BOT_NAME`, `SUPPORT_CHANNEL`, Spotify keys, extra `STRING_SESSION2-5`, `LOGGER_ID`, etc. See `.env.example`.

---

## 🚀 1. Render.com (Free)

1. Push this folder to a GitHub repo (or use Blueprint).
2. New → Web Service → Connect repo.
3. Build: `pip install -r requirements.txt`
4. Start: `python3 -m RUHIMUSIC`
5. Add all required env vars above.
6. Deploy. Health check path: `/health`

> Free tier sleeps after inactivity. First request wakes it.

---

## 🚀 2. Heroku

```bash
heroku create your-app-name
heroku config:set BOT_TOKEN=...
heroku config:set API_ID=...
heroku config:set API_HASH=...
heroku config:set STRING_SESSION=...
heroku config:set MONGO_DB_URI=...
heroku config:set OWNER_ID=...
git push heroku main
```

Procfile is already `web: python3 -m RUHIMUSIC`.

---

## 🚀 3. VPS / Linux (Ubuntu recommended)

```bash
sudo apt update && sudo apt install -y python3-pip python3-venv ffmpeg git
git clone <your-repo> && cd angel-music-deploy
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
nano .env   # fill required values
python3 -m RUHIMUSIC
```

**Background (systemd example):**

```ini
[Unit]
Description=Angel Music Bot
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/angel-music-deploy
EnvironmentFile=/home/ubuntu/angel-music-deploy/.env
ExecStart=/home/ubuntu/angel-music-deploy/venv/bin/python3 -m RUHIMUSIC
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now angel-music
```

---

## 🚀 4. Docker

```bash
docker build -t angel-music .
docker run -d --name angel-music \
  -e BOT_TOKEN=... \
  -e API_ID=... \
  -e API_HASH=... \
  -e STRING_SESSION=... \
  -e MONGO_DB_URI=... \
  -e OWNER_ID=... \
  -p 3000:3000 \
  angel-music
```

---

## 📝 How to get STRING_SESSION

Use any official Pyrogram string session generator (or Telethon → convert).  
The assistant account must be in the groups where you want voice chat.

---

## 🛠 Local test

```bash
cp .env.example .env
# edit .env
export $(grep -v '^#' .env | xargs)
python3 -m RUHIMUSIC
```

---

## Features (high level)

- YouTube / Spotify / SoundCloud / Telegram / Apple / Resso play
- Voice Chat (group calls) with seek, speed, queue, loop
- Multi-language strings (hi, en, ar, ta, te, bn, …)
- Admin tools, welcome, couples, AI/GPT helpers, song download, etc.
- Colored buttons + inline controls
- MongoDB for users, chats, bans, settings

Made deploy-ready for any hosting. Set the env vars and go.
