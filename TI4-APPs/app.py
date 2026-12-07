"""TI4 draft room backend. Independent prototype. No TI4 Lab source copied.

Run: uvicorn app:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("TI4_DB_PATH", "/data/ti4.sqlite"))

FACTIONS = [
    "Federacja Sol", "Baronia Letnev", "Emirat Hacan", "Królestwo Xxcha",
    "Uniwersytety Jol-Nar", "Bractwo Yin", "Sojusz Naalu", "Arborec",
    "Nekrowirus", "Widma z Creussa", "Żagwie Muaat", "Rój Sardakk N'orr",
    "Plemiona Yssaril", "Klan Saar", "Koalicja Mentaków", "L1Z1X", "Winnu",
    "Geno-czarownicy Mahactów", "Koteria Vuil’raith", "Tytani Ul", "Nomadzi",
    "Konklawa Argentów", "Sojusz Naaz-Rokha", "Empirianie",
]
# Illustration-only tile labels, preserved from the previous demo. Not a game tile database.
BLUE_TILES = [
    (19, "Wellon"), (20, "Vefut II"), (21, "Thibah"), (22, "Tar’Mann"),
    (23, "Saudor"), (24, "Mehar Xull"), (25, "Quann"), (26, "Lodor"),
    (27, "New Albion"), (28, "Zohbat"), (29, "Mellon"), (30, "Starpoint"),
    (31, "Centauri"), (32, "Lazar"), (33, "Mecatol szlak"), (34, "Arinam"),
    (35, "Bereġ"), (36, "Abyz"), (37, "Fria"), (38, "Torkan"),
]
RED_TILES = [
    (39, "Pole asteroid"), (40, "Supernowa"), (41, "Mgławica"),
    (42, "Szczelina graw."), *[(i, "Pusty układ") for i in range(43, 51)],
]
HOME_INDICES = [19, 24, 28, 33]


def make_positions() -> list[dict[str, int]]:
    positions = [{"q": 0, "r": 0, "ring": 0}]
    directions = [(1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1)]
    for radius in (1, 2, 3):
        q, r = -radius, radius
        for dq, dr in directions:
            for _ in range(radius):
                positions.append({"q": q, "r": r, "ring": radius})
                q += dq
                r += dr
    return positions


POSITIONS = make_positions()
assert len(POSITIONS) == 37
assert len(HOME_INDICES) == 4
assert all(POSITIONS[i]["ring"] == 3 for i in HOME_INDICES)


def sha256(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def equal_digest(saved: str | None, token: str | None) -> bool:
    return bool(saved and token and hmac.compare_digest(saved, sha256(token)))


def shuffled(seq: list[Any]) -> list[Any]:
    data = seq.copy()
    secrets.SystemRandom().shuffle(data)
    return data


def generate_state(old_seats: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    factions = shuffled(FACTIONS)
    blue = shuffled([{"id": n, "name": name, "type": "blue"} for n, name in BLUE_TILES])
    red = shuffled([{"id": n, "name": name, "type": "red"} for n, name in RED_TILES])
    hands = []
    for _ in range(4):
        hands.append(blue[:5] + red[:3])
        del blue[:5]
        del red[:3]
    seats = old_seats if old_seats is not None else [
        {"name": f"Gracz {i+1}", "secret_hash": None, "choice": None}
        for i in range(4)
    ]
    seats = [{**seat, "choice": None} for seat in seats]
    return {
        "stage": "rasy", "seats": seats,
        "faction_options": [factions[i*3:i*3+3] for i in range(4)],
        "speaker": secrets.randbelow(4),
        "hands": hands,
        "placed": {},
        "step": 0,
    }


app = FastAPI(title="TI4 Draft Multiplayer", docs_url=None, redoc_url=None)


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH, timeout=15) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA busy_timeout=15000")
        db.execute("""
            CREATE TABLE IF NOT EXISTS rooms (
                id TEXT PRIMARY KEY,
                created REAL NOT NULL,
                admin_hash TEXT NOT NULL,
                state TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1
            )
        """)


init_db()
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


@contextmanager
def tx(room_id: str):
    with sqlite3.connect(DB_PATH, timeout=15, isolation_level=None) as db:
        db.execute("PRAGMA busy_timeout=15000")
        db.execute("BEGIN IMMEDIATE")
        try:
            row = db.execute(
                "SELECT state, version, admin_hash FROM rooms WHERE id = ?", (room_id,)
            ).fetchone()
            if row is None:
                raise HTTPException(404, "Nie ma takiego pokoju")
            state = json.loads(row[0])
            yield state, row[2]
            db.execute(
                "UPDATE rooms SET state = ?, version = version + 1 WHERE id = ?",
                (json.dumps(state, ensure_ascii=False), room_id),
            )
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise


def owner_index(state: dict[str, Any], token: str | None) -> int | None:
    for i, seat in enumerate(state["seats"]):
        if equal_digest(seat.get("secret_hash"), token):
            return i
    return None


def require_seat(state: dict[str, Any], token: str | None) -> int:
    result = owner_index(state, token)
    if result is None:
        raise HTTPException(403, "Zarezerwuj miejsce w tym pokoju")
    return result


def require_admin(admin_hash: str, token: str | None) -> None:
    if not equal_digest(admin_hash, token):
        raise HTTPException(403, "Tylko organizator może wykonać tę operację")


def turn_at(speaker: int, step: int) -> int:
    m = step % 8
    return (speaker + (m if m < 4 else 7 - m)) % 4


def first_available_ring(state: dict[str, Any]) -> int | None:
    for i, pos in enumerate(POSITIONS):
        if i and i not in HOME_INDICES and str(i) not in state["placed"]:
            return pos["ring"]
    return None


class ClaimIn(BaseModel):
    seat: int = Field(ge=0, le=3)
    name: str = Field(min_length=1, max_length=32)


class FactionIn(BaseModel):
    faction: str = Field(min_length=1, max_length=80)


class PlaceIn(BaseModel):
    tile_id: int = Field(ge=1)
    index: int = Field(ge=1, le=36)


class SeatIn(BaseModel):
    seat: int = Field(ge=0, le=3)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/rooms", status_code=201)
def create_room():
    for _ in range(3):
        rid = secrets.token_urlsafe(7)
        admin = secrets.token_urlsafe(32)
        try:
            with sqlite3.connect(DB_PATH, timeout=15) as db:
                db.execute(
                    "INSERT INTO rooms (id, created, admin_hash, state, version) VALUES (?,?,?,?,1)",
                    (rid, time.time(), sha256(admin), json.dumps(generate_state(), ensure_ascii=False)),
                )
            return {"room_id": rid, "admin_token": admin, "path": f"/r/{rid}"}
        except sqlite3.IntegrityError:
            continue
    raise HTTPException(500, "Nie udało się utworzyć pokoju")


@app.get("/api/rooms/{room_id}")
def room_state(
    room_id: str,
    x_seat_token: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
):
    with sqlite3.connect(DB_PATH, timeout=15) as db:
        row = db.execute(
            "SELECT state, version, admin_hash FROM rooms WHERE id = ?", (room_id,)
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Nie ma takiego pokoju")
    state, version, admin_hash = json.loads(row[0]), row[1], row[2]
    me = owner_index(state, x_seat_token)
    is_admin = equal_digest(admin_hash, x_admin_token)
    public = {
        "id": room_id,
        "version": version,
        "stage": state["stage"],
        "speaker": state["speaker"],
        "step": state["step"],
        "turn": turn_at(state["speaker"], state["step"]) if state["step"] < 32 else None,
        "seats": [
            {"name": s["name"], "claimed": bool(s["secret_hash"]), "choice": s["choice"]}
            for s in state["seats"]
        ],
        "placed": state["placed"],
        "my_seat": me,
        "my_options": state["faction_options"][me] if me is not None else None,
        "my_hand": state["hands"][me] if me is not None else None,
        "is_admin": is_admin,
        "remaining": [
            sum(tile["id"] not in {p["id"] for p in state["placed"].values()} for tile in hand)
            for hand in state["hands"]
        ],
    }
    return public


@app.post("/api/rooms/{room_id}/claim")
def claim(room_id: str, body: ClaimIn):
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Podaj imię gracza")
    token = secrets.token_urlsafe(32)
    with tx(room_id) as (state, admin_hash):
        if state["stage"] != "rasy":
            raise HTTPException(409, "Draft został już rozpoczęty")
        if state["seats"][body.seat]["secret_hash"]:
            raise HTTPException(409, "To miejsce jest już zarezerwowane")
        state["seats"][body.seat]["name"] = name
        state["seats"][body.seat]["secret_hash"] = sha256(token)
    return {"seat_token": token, "seat": body.seat}


@app.post("/api/rooms/{room_id}/faction")
def choose_faction(
    room_id: str,
    body: FactionIn,
    x_seat_token: str | None = Header(default=None),
):
    with tx(room_id) as (state, admin_hash):
        seat = require_seat(state, x_seat_token)
        if state["stage"] != "rasy":
            raise HTTPException(409, "Etap wyboru ras został zakończony")
        if body.faction not in state["faction_options"][seat]:
            raise HTTPException(400, "Ta rasa nie jest w Twoim przydziale")
        state["seats"][seat]["choice"] = body.faction
    return {"ok": True}


@app.post("/api/rooms/{room_id}/start")
def start_map(room_id: str, x_admin_token: str | None = Header(default=None)):
    with tx(room_id) as (state, admin_hash):
        require_admin(admin_hash, x_admin_token)
        if state["stage"] != "rasy":
            raise HTTPException(409, "Draft mapy już się rozpoczął")
        if any(not s["secret_hash"] or not s["choice"] for s in state["seats"]):
            raise HTTPException(409, "Wszyscy czterej gracze muszą zająć miejsce i wybrać rasę")
        state["stage"] = "mapa"
    return {"ok": True}


@app.post("/api/rooms/{room_id}/place")
def place(
    room_id: str,
    body: PlaceIn,
    x_seat_token: str | None = Header(default=None),
):
    with tx(room_id) as (state, admin_hash):
        seat = require_seat(state, x_seat_token)
        if state["stage"] != "mapa" or state["step"] >= 32:
            raise HTTPException(409, "Nie trwa etap układania heksów")
        if turn_at(state["speaker"], state["step"]) != seat:
            raise HTTPException(403, "Teraz ruch ma inny gracz")
        if body.index in HOME_INDICES or str(body.index) in state["placed"]:
            raise HTTPException(409, "To pole jest zajęte")
        ring = first_available_ring(state)
        if ring is None or POSITIONS[body.index]["ring"] != ring:
            raise HTTPException(409, "Wypełnij najpierw wewnętrzny pierścień")
        tile = next((t for t in state["hands"][seat] if t["id"] == body.tile_id), None)
        if tile is None:
            raise HTTPException(400, "Nie masz takiego heksu")
        if any(t["id"] == body.tile_id for t in state["placed"].values()):
            raise HTTPException(409, "Ten heks jest już na planszy")
        state["placed"][str(body.index)] = tile
        state["step"] += 1
        if state["step"] == 32:
            state["stage"] = "done"
    return {"ok": True}


@app.post("/api/rooms/{room_id}/release")
def release(
    room_id: str,
    body: SeatIn,
    x_admin_token: str | None = Header(default=None),
):
    with tx(room_id) as (state, admin_hash):
        require_admin(admin_hash, x_admin_token)
        if state["stage"] != "rasy":
            raise HTTPException(409, "Nie można zwolnić miejsca po rozpoczęciu mapy")
        state["seats"][body.seat] = {
            "name": f"Gracz {body.seat+1}", "secret_hash": None, "choice": None
        }
    return {"ok": True}


@app.post("/api/rooms/{room_id}/reset")
def reset(room_id: str, x_admin_token: str | None = Header(default=None)):
    with tx(room_id) as (state, admin_hash):
        require_admin(admin_hash, x_admin_token)
        new = generate_state(old_seats=state["seats"])
        state.clear()
        state.update(new)
    return {"ok": True}


@app.get("/r/{room_id}", include_in_schema=False)
def room_page(room_id: str):
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/", include_in_schema=False)
def home_page():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)
