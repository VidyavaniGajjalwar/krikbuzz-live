# Krikbuzz Live
A real-time cricket match centre with AI.

**Live:** https://krikbuzz-live-hfn8.onrender.com

## Features
- Looping ball simulator (match `demo`), one ball about every 2.5 seconds
- WebSocket scoreboard and ball feed, with catch-up after network loss
- Signup/login, next-ball predictions, leaderboard, fan chat
- AI commentary, "Ask the match" and chat moderation (Groq)

## Run locally
    pip install -r requirements.txt
    python -m uvicorn main:app --reload

Optional environment variables: `DATABASE_URL` (Postgres), `GROQ_API_KEY`, `GROQ_MODEL`.

## Files
`main.py` server, simulator, WebSocket hub - `auth.py` login - `ai.py` LLM calls - `index.html` web client

Built with help from an AI assistant.
