"""Signup and login. Passwords are stored only as salted hashes."""
import asyncio, hashlib, hmac, secrets

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter()
users = {}     # name -> {"salt", "hash", "token", "points"}
tokens = {}    # token -> name
pool = None    # database, set by load()


class Login(BaseModel):
    name: str = Field(min_length=3, max_length=20, pattern=r"^\w+$")
    password: str = Field(min_length=6, max_length=50)


def hash_pw(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 100_000).hex()


async def load(db):
    """Run once at startup: create the table and read all users into memory."""
    global pool
    pool = db
    await pool.execute("create table if not exists users(name text primary key, salt text, hash text, token text, points int)")
    await pool.execute("alter table users enable row level security")
    for row in await pool.fetch("select * from users"):
        user = dict(row)
        name = user.pop("name")
        users[name] = user
        tokens[user["token"]] = name


async def save(name):
    if pool:
        u = users[name]
        await pool.execute("insert into users values($1,$2,$3,$4,$5) on conflict(name) do update set token=$4, points=$5",
                           name, u["salt"], u["hash"], u["token"], u["points"])


async def new_token(name):
    tokens.pop(users[name]["token"], None)          # old login stops working
    token = secrets.token_urlsafe(24)
    users[name]["token"] = token
    tokens[token] = name
    await save(name)
    return {"name": name, "token": token}


@router.post("/signup")
async def signup(d: Login):
    salt = secrets.token_hex(16)
    hashed = await asyncio.to_thread(hash_pw, d.password, salt)    # slow work, keep balls flowing
    if d.name in users:
        raise HTTPException(409, "Name already taken")
    users[d.name] = {"salt": salt, "hash": hashed, "token": None, "points": 0}
    return await new_token(d.name)


@router.post("/login")
async def login(d: Login):
    u = users.get(d.name)
    if not u or not hmac.compare_digest(u["hash"], await asyncio.to_thread(hash_pw, d.password, u["salt"])):
        raise HTTPException(401, "Wrong name or password")
    return await new_token(d.name)
