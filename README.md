# Telegram Account Manager Bot

A Telegram bot built with Python that helps a single administrator register and manage Telegram accounts through a chat-based interface.

## Features

- Register accounts through phone verification
- Support for login code flow and 2FA password flow
- Store account metadata in SQLite
- View registered accounts from an inline menu
- Update first name, bio, username, and profile photo
- Remove usernames and delete accounts from the database
- Restrict access to one configured administrator

## Tech Stack

- Python
- python-telegram-bot
- Telethon
- SQLite
- nest-asyncio

## Project Structure

```text
.
├── bot.py
├── requirements.txt
├── .env.example
├── .gitignore
├── README.md
└── instructions.mb
```

## Requirements

- Python 3.10+
- A Telegram bot token
- Telegram API credentials
- Your Telegram numeric user ID for admin-only access

## Installation

```bash
pip install -r requirements.txt
```

## Configuration

Create a `.env` file based on `.env.example` and set the required values:

```env
BOT_TOKEN=your_telegram_bot_token
API_ID=your_telegram_api_id
API_HASH=your_telegram_api_hash
ADMIN_ID=your_telegram_user_id
DB_FILENAME=accounts.db
```

## Run

```bash
python bot.py
```

## Commands

- `/start` — open the main menu
- `/accounts` — list all registered accounts

## Security Notes

- Do not upload `.env`, databases, or session files
- Do not hardcode credentials in the source code
- If credentials were exposed in a previous version, rotate them before deploying

## Notes

This repository was prepared for safe GitHub publication by removing hardcoded secrets and converting the project text and interface fully to English.
