"""TI4 draft room backend. Independent prototype. No TI4 Lab source copied.

Run: uvicorn app:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any, Literal

from storage import DB_PATH, DuplicateRoomError, init_db, insert_room, read_room, tx, save_room, list_saved_rooms
from galaxy import (POSITIONS, LAYOUTS, config_for, home_indices_for, fixed_lanes_for,
                    draft_indices_for, total_tiles_for, extra_pending, turn_at, turn_for,
                    first_available_ring, neighbors_for, layout_metadata)

from fastapi import FastAPI, Header, HTTPException, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent

FACTIONS = [
    "Federacja Sol", "Baronia Letnev", "Emirat Hacan", "Królestwo Xxcha",
    "Uniwersytety Jol-Nar", "Bractwo Yin", "Sojusz Naalu", "Arborec",
    "Nekrowirus", "Widma z Creussa", "Żagwie Muaat", "Rój Sardakk N'orr",
    "Plemiona Yssaril", "Klan Saar", "Koalicja Mentaków", "L1Z1X", "Winnu",
    "Geno-czarownicy Mahactów", "Koteria Vuil’raith", "Tytani Ul", "Nomadzi",
    "Konklawa Argentów", "Sojusz Naaz-Rokha", "Empirianie",
]
# Wartości kafelków: podstawka + Proroctwo królów, bez innych dodatków.
# Metadane zawierają nazwy, zasoby, wpływy, specjalizacje technologiczne,
# cechy, legendarność, tunele i anomalie. Źródło: dołączony katalog TSV.
TECH_SPECIALTIES = {
    "BIOTIC": "biotyka",
    "CYBERNETIC": "cybernetyka",
    "PROPULSION": "napędy",
    "WARFARE": "wojna",
}
PLANET_TRAITS = {
    "CULTURAL": "kulturowa",
    "INDUSTRIAL": "przemysłowa",
    "HAZARDOUS": "niegościnna",
}
WORMHOLES = {"ALPHA": "alfa", "BETA": "beta", "GAMMA": "gamma"}
ANOMALIES = {
    "GRAVITY_RIFT": "Szczelina grawitacyjna",
    "NEBULA": "Mgławica",
    "SUPERNOVA": "Supernowa",
    "ASTEROID_FIELD": "Pole asteroid",
}


def load_tiles_catalog() -> list[dict[str, Any]]:
    source = BASE_DIR / "data" / "tiles_catalog.tsv"
    result: list[dict[str, Any]] = []
    seen: set[int] = set()
    for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        columns = line.split("|")
        if len(columns) != 5:
            raise ValueError(f"Nieprawidłowy katalog (wiersz {number})")
        tile_id_str, color, planet_string, wormhole_string, anomaly_string = columns
        tile_id = int(tile_id_str)
        if tile_id in seen or color not in ("B", "R"):
            raise ValueError(f"Nieprawidłowy numer/kolor heksu: {tile_id}")
        seen.add(tile_id)
        planets = []
        for planet_string_item in planet_string.split(";") if planet_string else []:
            details = planet_string_item.split("~")
            if len(details) != 6:
                raise ValueError(f"Nieprawidłowe dane planety: {planet_string_item}")
            planet_name, resources, influence, tech, trait, legendary = details
            specialties = [TECH_SPECIALTIES[x] for x in tech.split(",") if x]
            planets.append({
                "name": planet_name,
                "resources": int(resources),
                "influence": int(influence),
                "specialties": specialties,
                "trait": PLANET_TRAITS.get(trait, ""),
                "legendary": legendary == "L",
            "legendary_ability": (
                "Atramentowi" if planet_name == "Primor" else
                "Imperialny magazyn broni" if planet_name == "Kres Nadziei" else ""
            ),
            })
        wormholes = [WORMHOLES[x] for x in wormhole_string.split(",") if x]
        anomalies = [ANOMALIES[x] for x in anomaly_string.split(",") if x]
        title = " / ".join(p["name"] for p in planets)
        if not title:
            title = " + ".join(anomalies) if anomalies else (
                "Pusty układ z tunelem" if wormholes else "Pusty układ"
            )
        result.append({
            "id": tile_id,
            "type": "blue" if color == "B" else "red",
            "name": title,
            "set": "podstawka" if tile_id <= 50 else "Proroctwo królów",
            "planets": planets,
            "resources": sum(p["resources"] for p in planets),
            "influence": sum(p["influence"] for p in planets),
            "wormholes": wormholes,
            "anomalies": anomalies,
            "legendary": any(p["legendary"] for p in planets),
        })
    if len(result) != 54 or sum(t["type"] == "blue" for t in result) != 36:
        raise ValueError("Niekompletny katalog kafelków TI4/PoK")
    return result


TILE_CATALOG = load_tiles_catalog()
TILES_BY_ID = {tile["id"]: tile for tile in TILE_CATALOG}
BLUE_TILES = [tile for tile in TILE_CATALOG if tile["type"] == "blue"]
RED_TILES = [tile for tile in TILE_CATALOG if tile["type"] == "red"]


def official_tile(tile: dict[str, Any]) -> dict[str, Any]:
    """Uporządkuj także dane ewentualnych starych pokoi utworzonych w demonstratorze."""
    return TILES_BY_ID.get(tile.get("id"), tile)


# Placement rules: LRR pp.4-5. Green home tiles are attached last.
# In new rooms we conservatively also count the Empyrean nebula at its
# fixed home position as an anomaly. Ordinary home systems are unrestricted.
# Old saved rooms retain their original validation/geometry.


def conflicts_at(state: dict[str, Any], tile: dict[str, Any], index: int) -> list[str]:
    neighbors = neighbors_for(state, index)
    adjacent = [official_tile(state["placed"][str(n)]) for n in neighbors
                if str(n) in state["placed"]]
    if state.get("board_version", 1) >= 2:
        for i, home in enumerate(home_indices_for(state)):
            if home in neighbors and state["seats"][i]["choice"] == "Empirianie":
                adjacent.append({"anomalies": ["Mgławica"], "wormholes": []})
    failures = []
    if tile.get("anomalies") and any(t.get("anomalies") for t in adjacent):
        failures.append("Sąsiedztwo dwóch układów z anomaliami")
    same = set(tile.get("wormholes", [])) & {w for t in adjacent for w in t.get("wormholes", [])}
    if same:
        failures.append("Sąsiedztwo tuneli tego samego rodzaju: " + ", ".join(sorted(same)))
    return failures


def active_hand(state, seat):
    if extra_pending(state):
        return [official_tile(state["extra_tile"])] if seat == state["speaker"] else []
    placed_ids = {t["id"] for t in state["placed"].values()}
    return [official_tile(t) for t in state["hands"][seat] if t["id"] not in placed_ids]


def legal_placements(state: dict[str, Any], seat: int) -> tuple[dict[str, list[int]], bool]:
    """The exception is available only if there is no clean tile/field pair."""
    ring = first_available_ring(state)
    if ring is None:
        return {}, False
    empty = [i for i in draft_indices_for(state) if POSITIONS[i]["ring"] == ring
             and str(i) not in state["placed"]]
    hand = active_hand(state, seat)
    allowed = {str(t["id"]): [] for t in hand}
    if not hand or not empty:
        return allowed, False
    clean = [(t["id"], i) for t in hand for i in empty if not conflicts_at(state, t, i)]
    if clean:
        for tile_id, index in clean:
            allowed[str(tile_id)].append(index)
        return allowed, False
    return {str(t["id"]): empty.copy() for t in hand}, True

def sha256(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def equal_digest(saved: str | None, token: str | None) -> bool:
    return bool(saved and token and hmac.compare_digest(saved, sha256(token)))


def shuffled(seq: list[Any]) -> list[Any]:
    data = seq.copy()
    secrets.SystemRandom().shuffle(data)
    return data


def generate_state(old_seats: list[dict[str, Any]] | None = None,
                   faction_mode: str = "random", table_name: str = "",
                   player_count: int = 4, board_layout: str = "standard",
                   vp_target: int = 10) -> dict[str, Any]:
    cfg = LAYOUTS.get((player_count, board_layout))
    if cfg is None:
        raise HTTPException(422, "Ten wariant mapy nie jest dostępny dla wybranej liczby graczy")
    factions = shuffled(FACTIONS)
    blue, red = shuffled(BLUE_TILES), shuffled(RED_TILES)
    hands = []
    for _ in range(player_count):
        hands.append(blue[:cfg["blue"]] + red[:cfg["red"]])
        del blue[:cfg["blue"]]
        del red[:cfg["red"]]
    seats = old_seats if old_seats is not None else [
        {"name": f"Gracz {i+1}", "secret_hash": None, "choice": None}
        for i in range(player_count)
    ]
    if len(seats) != player_count:
        raise ValueError("Seat count mismatch")
    seats = [{**seat, "choice": None} for seat in seats]
    return {
        "stage": "rasy", "seats": seats, "home_indices": list(cfg["homes"]),
        "board_version": 2, "board_layout": board_layout, "vp_target": vp_target,
        "faction_mode": faction_mode, "table_name": table_name,
        "faction_options": [factions[i*3:i*3+3] for i in range(player_count)]
                           if faction_mode == "random" else [FACTIONS.copy() for _ in seats],
        "speaker": secrets.randbelow(player_count), "hands": hands,
        "extra_tile": red[0] if cfg["extra"] else None,
        "placed": {}, "step": 0,
    }

app = FastAPI(title="TI4 Draft Multiplayer", docs_url=None, redoc_url=None)


init_db()
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")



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




def placement_history(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Read-only timeline for the current draft. Python JSON object insertion
    order is preserved by json.loads/json.dumps and by our Postgres TEXT column.
    It cannot prove a person's identity; only the claimed seat that made a move.
    """
    moves = []
    for step, (board_index, tile) in enumerate(state["placed"].items()):
        seat = turn_for(state, step)
        official = official_tile(tile)
        index = int(board_index)
        moves.append({
            "move": step + 1,
            "extra": bool(step == 0 and state.get("extra_tile") is not None),
            "seat": seat,
            "player": state["seats"][seat]["name"],
            "index": index,
            "ring": POSITIONS[index]["ring"],
            "tile_id": official["id"],
            "tile_name": official["name"],
            "tile_type": official["type"],
            "anomalies": official.get("anomalies", []),
            "wormholes": official.get("wormholes", []),
        })
    return moves




class ClaimIn(BaseModel):
    seat: int = Field(ge=0, le=5)
    name: str = Field(min_length=1, max_length=32)


class FactionIn(BaseModel):
    faction: str = Field(min_length=1, max_length=80)


class PlaceIn(BaseModel):
    tile_id: int = Field(ge=1)
    index: int = Field(ge=1, le=60)


class SeatIn(BaseModel):
    seat: int = Field(ge=0, le=5)



def faction_mode_for(state: dict[str, Any]) -> str:
    return state.get("faction_mode", "random")


def available_factions(state: dict[str, Any], seat: int) -> list[str]:
    if faction_mode_for(state) == "free":
        taken = {s["choice"] for i, s in enumerate(state["seats"]) if i != seat}
        return [f for f in FACTIONS if f not in taken]
    return state["faction_options"][seat]


def require_library(token: str | None) -> str:
    if token is None or re.fullmatch(r"[a-f0-9]{64}", token) is None:
        raise HTTPException(400, "Brak prawidłowego klucza historii stołów")
    return sha256(token)


def table_name_for(state: dict[str, Any], room_id: str) -> str:
    return state.get("table_name") or f"Stół {room_id}"


class CreateRoomIn(BaseModel):
    table_name: str = Field(default="", max_length=80)
    faction_mode: Literal["random", "free"] = "random"
    player_count: int = Field(default=4, ge=3, le=6)
    board_layout: Literal["standard", "hyperlanes", "large"] = "standard"
    vp_target: Literal[10, 14] = 10


class SaveRoomIn(BaseModel):
    label: str = Field(default="", max_length=80)


@app.get("/health")
def health():
    return {"status": "ok", "tiles": len(TILE_CATALOG), "catalog": "base+pok"}


@app.get("/api/tiles")
def tiles_catalog():
    """Publiczny katalog faktycznych heksów z podstawki i Proroctwa królów."""
    return TILE_CATALOG


@app.post("/api/rooms", status_code=201)
def create_room(body: CreateRoomIn | None = None,
                x_library_token: str | None = Header(default=None)):
    settings = body if body is not None else CreateRoomIn()
    library_hash = require_library(x_library_token) if x_library_token is not None else None
    if (settings.player_count, settings.board_layout) not in LAYOUTS:
        raise HTTPException(422, "Nieprawidłowy wariant mapy dla tej liczby graczy")
    for _ in range(3):
        rid = secrets.token_urlsafe(7)
        admin = secrets.token_urlsafe(32)
        name = settings.table_name.strip() or f"Stół {rid}"
        try:
            insert_room(
                rid, time.time(), sha256(admin),
                json.dumps(generate_state(faction_mode=settings.faction_mode, table_name=name,
                                          player_count=settings.player_count, board_layout=settings.board_layout,
                                          vp_target=settings.vp_target), ensure_ascii=False),
                library_hash=library_hash, label=name,
            )
            return {"room_id": rid, "admin_token": admin, "path": f"/r/{rid}"}
        except DuplicateRoomError:
            continue
    raise HTTPException(500, "Nie udało się utworzyć pokoju")


@app.get("/api/table-history")
def table_history(response: Response, x_library_token: str | None = Header(default=None)):
    response.headers["Cache-Control"] = "no-store"
    library_hash = require_library(x_library_token)
    tables = []
    for rid, created, raw_state, label, saved_at in list_saved_rooms(library_hash):
        state = json.loads(raw_state)
        tables.append({
            "id": rid, "label": label or table_name_for(state, rid),
            "table_name": table_name_for(state, rid),
            "faction_mode": faction_mode_for(state),
            "player_count": len(state["seats"]),
            "board_layout": state.get("board_layout", "standard"),
            "total_tiles": total_tiles_for(state),
            "created": created, "saved_at": saved_at,
            "stage": state["stage"], "step": state["step"],
            "seats": [
                {"name": s["name"], "claimed": bool(s["secret_hash"]), "choice": s["choice"]}
                for s in state["seats"]
            ],
            "speaker": state["speaker"],
        })
    return {"tables": tables}


@app.post("/api/rooms/{room_id}/save")
def bookmark_room(room_id: str, body: SaveRoomIn | None = None,
                  x_library_token: str | None = Header(default=None)):
    library_hash = require_library(x_library_token)
    if read_room(room_id) is None:
        raise HTTPException(404, "Nie ma takiego pokoju")
    label = body.label.strip() if body is not None else ""
    save_room(library_hash, room_id, label, time.time())
    return {"ok": True}


@app.get("/api/rooms/{room_id}")
def room_state(
    room_id: str,
    x_seat_token: str | None = Header(default=None),
    x_admin_token: str | None = Header(default=None),
):
    row = read_room(room_id)
    if row is None:
        raise HTTPException(404, "Nie ma takiego pokoju")
    state, version, admin_hash = json.loads(row[0]), row[1], row[2]
    me = owner_index(state, x_seat_token)
    is_admin = equal_digest(admin_hash, x_admin_token)
    placed_ids = {t["id"] for t in state["placed"].values()}
    remaining_by_color = [
        {
            "blue": sum(t["type"] == "blue" and t["id"] not in placed_ids for t in hand),
            "red": sum(t["type"] == "red" and t["id"] not in placed_ids for t in hand),
        }
        for hand in state["hands"]
    ]
    current = turn_for(state) if state["step"] < total_tiles_for(state) else None
    can_place = state["stage"] == "mapa" and me is not None and current == me
    legal, forced = legal_placements(state, me) if can_place else ({}, False)
    public = {
        **layout_metadata(state),
        "id": room_id,
        "table_name": table_name_for(state, room_id),
        "faction_mode": faction_mode_for(state),
        "version": version,
        "stage": state["stage"],
        "speaker": state["speaker"],
        "step": state["step"],
        "turn": current,
        "active_ring": first_available_ring(state) if state["stage"] == "mapa" else None,
        "extra_pending": state["stage"] == "mapa" and extra_pending(state),
        "extra_tile": official_tile(state["extra_tile"]) if state["stage"] == "mapa" and extra_pending(state) else None,
        "seats": [
            {"name": s["name"], "claimed": bool(s["secret_hash"]), "choice": s["choice"]}
            for s in state["seats"]
        ],
        "placed": {k: official_tile(v) for k, v in state["placed"].items()},
        "placement_history": placement_history(state),
        "my_seat": me,
        "my_options": available_factions(state, me) if me is not None else None,
        "my_hand": ([official_tile(t) for t in state["hands"][me]] +
                    ([official_tile(state["extra_tile"])] if state["stage"] == "mapa" and extra_pending(state) and me == state["speaker"] else [])) if me is not None else None,
        "is_admin": is_admin,
        "legal_targets": legal,
        "forced_placement": forced,
        "remaining": [c["blue"] + c["red"] for c in remaining_by_color],
        "remaining_by_color": remaining_by_color,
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
        if body.seat >= len(state["seats"]):
            raise HTTPException(422, "Nie ma takiego miejsca przy tym stole")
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
        if faction_mode_for(state) == "free":
            if body.faction not in FACTIONS:
                raise HTTPException(400, "Nieznana rasa")
            if body.faction not in available_factions(state, seat):
                raise HTTPException(409, "Inny gracz już wybrał tę rasę")
        elif body.faction not in state["faction_options"][seat]:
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
            raise HTTPException(409, "Wszyscy gracze muszą zająć miejsce i wybrać rasę")
        if len({s["choice"] for s in state["seats"]}) != len(state["seats"]):
            raise HTTPException(409, "Każdy gracz musi wybrać inną rasę")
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
        if state["stage"] != "mapa" or state["step"] >= total_tiles_for(state):
            raise HTTPException(409, "Nie trwa etap układania heksów")
        if turn_for(state) != seat:
            raise HTTPException(403, "Teraz ruch ma inny gracz")
        if body.index not in draft_indices_for(state) or str(body.index) in state["placed"]:
            raise HTTPException(409, "To pole jest zajęte, jest domem/korytarzem lub nie należy do tej mapy")
        ring = first_available_ring(state)
        if ring is None or POSITIONS[body.index]["ring"] != ring:
            raise HTTPException(409, "Wypełnij najpierw wewnętrzny pierścień")
        tile = next((t for t in active_hand(state, seat) if t["id"] == body.tile_id), None)
        if tile is None:
            raise HTTPException(400, "Nie masz takiego dostępnego heksu; przy dodatkowym czerwonym heksie najpierw umieść właśnie go")
        if any(t["id"] == body.tile_id for t in state["placed"].values()):
            raise HTTPException(409, "Ten heks jest już na planszy")
        allowed, forced = legal_placements(state, seat)
        if body.index not in allowed.get(str(body.tile_id), []):
            issues = conflicts_at(state, official_tile(tile), body.index)
            explanation = "; ".join(issues) if issues else "Nieprawidłowy ruch"
            raise HTTPException(409, explanation + ". Wybierz inny heks lub pole; wyjątek jest dozwolony tylko gdy nie ma innej możliwości.")
        state["placed"][str(body.index)] = official_tile(tile)
        state["step"] += 1
        if state["step"] == total_tiles_for(state):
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
        if body.seat >= len(state["seats"]):
            raise HTTPException(422, "Nie ma takiego miejsca przy tym stole")
        state["seats"][body.seat] = {
            "name": f"Gracz {body.seat+1}", "secret_hash": None, "choice": None
        }
    return {"ok": True}


@app.post("/api/rooms/{room_id}/reset")
def reset(room_id: str, x_admin_token: str | None = Header(default=None)):
    with tx(room_id) as (state, admin_hash):
        require_admin(admin_hash, x_admin_token)
        # Legacy clients cannot wipe an existing draft; make a separate room instead.
        raise HTTPException(409, "Utwórz nowy stół. Istniejący stół pozostanie w historii.")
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