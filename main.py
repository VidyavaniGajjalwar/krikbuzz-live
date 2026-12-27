import asyncio, json, os, random, time
from collections import deque
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import ai, auth

clients = set()              # connected fans
balls = deque(maxlen=300)    # recent balls, used for catch-up
chats = deque(maxlen=50)
tasks = set()                # background database writes
guesses = {}                 # name -> pick for the NEXT ball
seq = int(time.time())       # ball number, keeps increasing even after restart
score = {"runs": 0, "wickets": 0, "balls": 0}
pool = None                  # database connection pool
OUTCOMES = ["0", "1", "2", "4", "6", "W"]
WEIGHTS = [32, 36, 10, 12, 5, 5]
TEXT = {"0": "Dot ball.", "1": "Single taken.", "2": "Two runs.",
        "4": "FOUR! To the boundary.", "6": "SIX! Out of the park.", "W": "WICKET! Big blow."}
last_ai = 0                  # when AI commentary was last requested
ai_task = None


async def save(kind, data):
    if not pool:
        return
    try:
        await pool.execute("insert into events(kind, data) values($1, $2)", kind, json.dumps(data))
        if kind == "ball" and data["seq"] % 500 == 0:   # keep the DB small
            await pool.execute("delete from events where id < (select max(id) - 5000 from events)")
    except Exception as e:
        print("db error:", e)    # a DB problem must not stop the match


async def send(ws, msg):
    try:
        await asyncio.wait_for(ws.send_json(msg), 1)    # slow fan can't block others
    except Exception:
        clients.discard(ws)


async def broadcast(msg):
    await asyncio.gather(*(send(c, msg) for c in list(clients)))


def leaders():
    scores = [(n, u["points"]) for n, u in auth.users.items() if u["points"]]
    return sorted(scores, key=lambda p: -p[1])[:10]


def next_ball():
    global seq
    if score["balls"] >= 120 or score["wickets"] >= 10:    # innings over, loop
        score.update(runs=0, wickets=0, balls=0)
    result = random.choices(OUTCOMES, WEIGHTS)[0]
    seq += 1
    score["balls"] += 1
    if result == "W":
        score["wickets"] += 1
    else:
        score["runs"] += int(result)
    over, ball = divmod(score["balls"] - 1, 6)
    return {"seq": seq, "over": f"{over}.{ball + 1}", "result": result, "text": TEXT[result], **score}


def background(job):
    """Run a slow job without delaying the next ball."""
    task = asyncio.create_task(job)
    tasks.add(task)
    task.add_done_callback(tasks.discard)


async def store(b, results):
    await save("ball", b)
    if pool and results:
        try:
            await pool.executemany("insert into predictions values($1,$2,$3,$4) on conflict do nothing", results)
            for name, _, _, correct in results:
                if correct:
                    await auth.save(name)
        except Exception as e:
            print("db error:", e)


async def add_commentary(b):
    text = await ai.commentary(b)
    if text:
        b["text"] = text
        await broadcast({"comment": {"seq": b["seq"], "text": text}})


async def simulator():
    global last_ai, ai_task
    while True:
        await asyncio.sleep(2.5)
        b = next_ball()
        results = [(name, b["seq"], pick, pick == b["result"]) for name, pick in guesses.items()]
        guesses.clear()
        for name, _, _, correct in results:
            if correct:
                auth.users[name]["points"] += 10
        balls.append(b)
        await broadcast({"type": "ball", "ball": b, "leaders": leaders()})
        if clients and b["result"] in ("6", "W") and time.time() - last_ai > 60:
            last_ai = time.time()
            ai_task = asyncio.create_task(add_commentary(b))    # never delays the next ball
        background(store(b, results))


@asynccontextmanager
async def lifespan(app):
    global pool, seq
    url = os.getenv("DATABASE_URL")
    if url:
        pool = await asyncpg.create_pool(url, statement_cache_size=0, min_size=1, max_size=4)
        await pool.execute("create table if not exists events(id bigserial primary key, kind text, data jsonb)")
        await pool.execute("alter table events enable row level security")
        await pool.execute("create table if not exists predictions(name text, ball bigint, pick text, correct boolean, primary key(name, ball))")
        await pool.execute("alter table predictions enable row level security")
        await auth.load(pool)
        for kind, target in (("ball", balls), ("chat", chats)):    # restore after restart
            rows = await pool.fetch("select data from events where kind=$1 order by id desc limit $2", kind, target.maxlen)
            target.extend(json.loads(r["data"]) for r in reversed(rows))
        if balls:
            seq = balls[-1]["seq"]
            score.update({k: balls[-1][k] for k in score})
    task = asyncio.create_task(simulator())
    yield
    task.cancel()


app = FastAPI(lifespan=lifespan)
app.include_router(auth.router)    # /signup and /login


@app.get("/")
def home():
    return FileResponse("index.html")


@app.api_route("/health", methods=["GET", "HEAD"])
def health():
    return {"ok": True, "seq": seq, "fans": len(clients)}


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=200)


@app.post("/ask")
async def ask(q: Question):
    return {"answer": await ai.ask(q.question, score, list(balls)[-30:])}


@app.websocket("/ws/demo")
async def demo(ws: WebSocket, last: int = 0):
    await ws.accept()
    try:
        await ws.send_json({"chats": list(chats), "leaders": leaders()})
        while missed := [b for b in balls if b["seq"] > last]:
            await ws.send_json({"balls": missed})
            last = missed[-1]["seq"]
        clients.add(ws)    # no await since the last check, so no ball is lost
        while True:
            m = await ws.receive_json()
            name = auth.tokens.get(str(m.get("token")))    # server decides who you are
            if not name:
                await ws.send_json({"notice": "Please log in", "logout": True})
                continue
            if m.get("type") == "chat" and str(m.get("text", "")).strip():
                chat = {"name": name, "text": str(m["text"])[:200]}
                if not await ai.is_allowed(chat["text"]):
                    await ws.send_json({"notice": "Message blocked by moderator"})
                    continue
                chats.append(chat)
                await broadcast({"chat": chat})
                await save("chat", chat)
            elif m.get("type") == "guess" and m.get("for") == seq + 1 and m.get("pick") in OUTCOMES:
                guesses.setdefault(name, m["pick"])    # late or second guess is ignored
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        clients.discard(ws)
