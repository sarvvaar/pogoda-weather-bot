# Pogoda: weather bot for Uzbekistan

A Telegram bot that gives the weather for any district or city in Uzbekistan. The bot speaks Uzbek.

## Features

- Search by place name in Latin or Cyrillic (e.g. *Chirchiq, Qarshi, Urgut, Nukus*), or send your location
- Current weather and a 24-hour hourly forecast
- Daily forecast subscriptions at a time the user picks
- Evening warnings when dangerous weather is expected tomorrow
- `/obuna` to view and cancel subscriptions

## Tech

Python · python-telegram-bot (with JobQueue) · httpx · Open-Meteo API · OpenStreetMap Nominatim · systemd

## Run locally

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # then put your token from @BotFather into .env
python bot.py
```

## Deploy

`deploy.sh` copies the bot to a Linux server over SSH, and `deploy/server_setup.sh` installs it as a systemd service (`deploy/pogoda.service`).
