FROM python:3.11-slim

WORKDIR /app

# System deps: ffmpeg (voice chat / audio), git, build tools for some packages
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    git \
    gcc \
    g++ \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app

# Platforms inject PORT; Flask keep_alive binds to it
EXPOSE 3000

CMD ["python3", "-m", "RUHIMUSIC"]
