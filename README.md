# KairoAI

KairoAI is a personal AI assistant that runs in two ways: as a Telegram bot and as an installable web app (PWA). Users can chat by text or voice, send photos, PDFs and links, generate images, and ask it to create files such as charts, documents and spreadsheets.

## Screenshots

| Sign in | Chat (dark mode) | Image generation |
|---|---|---|
| ![Sign-in screen](screenshots/login.png) | ![Chat screen](screenshots/chat-dark.png) | ![Image generation](screenshots/image-generation.png) |

## Features

- **Chat** on the web and on Telegram, with streaming replies in the web app
- **Voice**: voice notes and voice mode (speech-to-text and text-to-speech)
- **Files**: read photos and PDFs, and create charts, diagrams, documents, spreadsheets, slides and calendar files
- **Image generation** from a text prompt
- **Web and data tools**: web search, nearby places, weather, exchange rates, news, Wikipedia, Reddit (read-only)
- **Knowledge base**: upload documents and ask questions about them
- **Memory and reminders**: saved facts per user and scheduled reminders
- **Accounts**: sign-up, login, private chats, and an owner-only admin console (users, usage, settings, logs)
- **Connectors** for outside apps (for example GitHub, Notion, Google) with an encrypted token store; actions that send, post or delete need confirmation
- **Demo mode** (`KAIRO_MOCK=1`) to try the web app with sample replies and no API keys

## Tech stack

- Python 3.12
- python-telegram-bot (Telegram bot)
- FastAPI + uvicorn (web app API)
- SQLite (users, chats, memory, knowledge base)
- LLM APIs: Google Gemini, xAI, Groq
- edge-tts for speech
- Frontend: HTML, CSS and vanilla JavaScript (installable PWA with a service worker)

## Project layout

```
bot.py            Telegram bot entry point
webapp.py         FastAPI web app (login, signup, chat API, voice, admin)
core.py           Shared logic: users, chats, memory, reminders, system prompt
llm.py            LLM providers (Gemini, xAI, Groq)
imagegen.py       Image generation
makers.py         File creation tools (charts, documents, spreadsheets, slides)
datatools.py      Read-only data sources (weather, rates, news, Wikipedia)
kb.py             Knowledge base
connectors.py     Connectors and encrypted token vault
reddit.py         Read-only Reddit access
admin_api.py      Owner-only admin console API
web/              Web app frontend (HTML, CSS, JS, icons, wallpapers)
test_mode.py      Offline tests with mocked AI and system calls
test_web.py       Web app checks in demo mode
```

## Run locally

Requires Python 3.11 or newer.

```bash
git clone https://github.com/syd6-cloud/kairo-ai.git
cd kairoai
python3 -m venv venv && . venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env`:

- `OWNER_ID`: your Telegram user ID (the owner account)
- `WEB_PASSWORD_HASH`: a bcrypt hash of the owner web password. Create one with:
  ```bash
  python -c "import bcrypt,getpass;print(bcrypt.hashpw(getpass.getpass().encode(),bcrypt.gensalt()).decode())"
  ```
- At least one AI key: `GEMINI_API_KEY`, `XAI_API_KEY` or `GROQ_API_KEY`
- `TELEGRAM_BOT_TOKEN`: only needed for the Telegram bot

Start the web app:

```bash
python webapp.py          # http://127.0.0.1:49490 (change with KAIRO_WEB_PORT)
```

Start the Telegram bot:

```bash
python bot.py
```

Try the web app without any AI keys (demo mode, sample replies):

```bash
KAIRO_MOCK=1 python webapp.py
```

By default the app keeps its data (database, `.env`, uploads) in the project folder. Set `KAIRO_HOME` to use another folder.

## Tests

```bash
python test_mode.py
```

The tests use a fake AI model and temporary databases, so they need no network and no keys.

## Notes

This is a showcase copy of the project. Server deployment files and private notes are not included, and all keys and passwords are left empty in `.env.example`.
