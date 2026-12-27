# Architecture

```mermaid
flowchart LR
  B[Browser] <-- WebSocket /ws/demo --> S[FastAPI server]
  B -- POST /signup /login /ask --> S
  SIM[Ball simulator] --> S
  S --> DB[(Supabase Postgres)]
  S --> AI[Groq LLM]
```

## Decisions
- **Fan-out:** each ball is sent from memory to all sockets together; the database write runs in the background. A slow socket is dropped after 1 second.
- **Catch-up:** every ball has an increasing `seq`. On reconnect the client sends `last`, and the server sends newer balls (up to 300).
- **Fair predictions:** the server accepts a pick only for the next `seq`; late or second picks are ignored.
- **Auth:** PBKDF2 salted password hashes; a random token identifies the user.
- **AI safety:** 8 calls per minute, timeouts, and fallbacks. If the LLM is down, moderation uses only a word list.

## Limits and next steps
- One server process holds live state. To scale: several servers with Redis pub/sub.
- No login rate limit yet; tokens do not expire.
