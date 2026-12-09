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


# Nowe pokoje: G1-G4 zgodnie z ruchem wskazówek zegara na planszy.
# Pokoje sprzed poprawki zachowują poprzednie oznaczenia domów.
LEGACY_HOME_INDICES = [19, 24, 28, 33]
HOME_INDICES = [19, 33, 28, 24]


def home_indices_for(state: dict[str, Any]) -> list[int]:
    return state.get("home_indices", LEGACY_HOME_INDICES)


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


# Normalne reguły budowania galaktyki (Living Rules Reference 2.0, s. 5):
# - pełny pierścień przed przejściem do następnego,
# - anomalie nie mogą sąsiadować z innymi anomaliami,
# - tunele tego samego typu nie mogą sąsiadować,
# - oba ograniczenia są uchylane wyłącznie, gdy nie ma innego ruchu.
# Sąsiedztwo dotyczy wspólnej krawędzi heksu (współrzędne axial).
AXIAL_DIRECTIONS = ((1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1))
POS_INDEX = {(p["q"], p["r"]): i for i, p in enumerate(POSITIONS)}
NEIGHBORS = tuple(
    tuple(POS_INDEX[(p["q"] + dq, p["r"] + dr)]
          for dq, dr in AXIAL_DIRECTIONS
          if (p["q"] + dq, p["r"] + dr) in POS_INDEX)
    for p in POSITIONS
)
assert len(NEIGHBORS[0]) == 6 and all(
    i in NEIGHBORS[j] for i, surrounding in enumerate(NEIGHBORS) for j in surrounding
)


def conflicts_at(state: dict[str, Any], tile: dict[str, Any], index: int) -> list[str]:
    """Wykryj naruszenia reguł sąsiedztwa przy danej próbie dołożenia kafelka."""
    adjacent = [official_tile(state["placed"][str(neighbor)])
                for neighbor in NEIGHBORS[index]
                if str(neighbor) in state["placed"]]
    failures = []
    if tile.get("anomalies") and any(t.get("anomalies") for t in adjacent):
        failures.append("Sąsiedztwo dwóch układów z anomaliami")
    same_wormholes = set(tile.get("wormholes", [])) & {
        w for t in adjacent for w in t.get("wormholes", [])
    }
    if same_wormholes:
        failures.append("Sąsiedztwo tuneli tego samego rodzaju: " + ", ".join(sorted(same_wormholes)))
    return failures


def legal_placements(state: dict[str, Any], seat: int) -> tuple[dict[str, list[int]], bool]:
    """Wyznacz legalne (kafelek, pole) na aktywnym pierścieniu.

    Jeśli choć jedna para z ręki gracza nie łamie żadnego ograniczenia,
    tylko takie pary wolno zagrać. Gdy nie ma ANI JEDNEGO legalnego ruchu,
    stosuje się wyjątek 'unless there is no other option' dla sąsiedztwa.
    Nie udostępniaj wyników innym graczom, bo ujawniłyby ich heksy.
    """
    current_ring = first_available_ring(state)
    if current_ring is None:
        return {}, False
    empty = [i for i, p in enumerate(POSITIONS)
             if p["ring"] == current_ring and i not in home_indices_for(state)
             and str(i) not in state["placed"]]
    placed_ids = {t["id"] for t in state["placed"].values()}
    hand = [official_tile(t) for t in state["hands"][seat] if t["id"] not in placed_ids]
    allowed = {str(t["id"]): [] for t in hand}
    if not hand or not empty:
        return allowed, False
    clean = [(t["id"], idx) for t in hand for idx in empty
             if not conflicts_at(state, t, idx)]
    if clean:
        for tile_id, idx in clean:
            allowed[str(tile_id)].append(idx)
        return allowed, False
    # W danym momencie nie ma już ruchu spełniającego obie reguły.
    # Wtedy wyjątek z instrukcji pozwala na sąsiedztwo.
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
                   faction_mode: str = "random", table_name: str = "") -> dict[str, Any]:
    factions = shuffled(FACTIONS)
    blue = shuffled(BLUE_TILES)
    red = shuffled(RED_TILES)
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
        "stage": "rasy", "seats": seats, "home_indices": HOME_INDICES.copy(),
        "faction_mode": faction_mode, "table_name": table_name,
        "faction_options": [factions[i*3:i*3+3] for i in range(4)] if faction_mode == "random" else [FACTIONS.copy() for _ in range(4)],
        "speaker": secrets.randbelow(4),
        "hands": hands,
        "placed": {},
        "step": 0,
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


def turn_at(speaker: int, step: int) -> int:
    m = step % 8
    return (speaker + (m if m < 4 else 7 - m)) % 4


def placement_history(state: dict[str, Any]) -> list[dict[str, Any]]:
    """Read-only timeline for the current draft. Python JSON object insertion
    order is preserved by json.loads/json.dumps and by our Postgres TEXT column.
    It cannot prove a person's identity; only the claimed seat that made a move.
    """
    moves = []
    for step, (board_index, tile) in enumerate(state["placed"].items()):
        seat = turn_at(state["speaker"], step)
        official = official_tile(tile)
        index = int(board_index)
        moves.append({
            "move": step + 1,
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


def first_available_ring(state: dict[str, Any]) -> int | None:
    for i, pos in enumerate(POSITIONS):
        if i and i not in home_indices_for(state) and str(i) not in state["placed"]:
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
    for _ in range(3):
        rid = secrets.token_urlsafe(7)
        admin = secrets.token_urlsafe(32)
        name = settings.table_name.strip() or f"Stół {rid}"
        try:
            insert_room(
                rid, time.time(), sha256(admin),
                json.dumps(generate_state(faction_mode=settings.faction_mode, table_name=name), ensure_ascii=False),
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
    public = {
        "id": room_id,
        "table_name": table_name_for(state, room_id),
        "faction_mode": faction_mode_for(state),
        "version": version,
        "stage": state["stage"],
        "speaker": state["speaker"],
        "home_indices": home_indices_for(state),
        "step": state["step"],
        "turn": turn_at(state["speaker"], state["step"]) if state["step"] < 32 else None,
        "seats": [
            {"name": s["name"], "claimed": bool(s["secret_hash"]), "choice": s["choice"]}
            for s in state["seats"]
        ],
        "placed": {k: official_tile(v) for k, v in state["placed"].items()},
        "placement_history": placement_history(state),
        "my_seat": me,
        "my_options": available_factions(state, me) if me is not None else None,
        "my_hand": [official_tile(t) for t in state["hands"][me]] if me is not None else None,
        "is_admin": is_admin,
        "legal_targets": (legal_placements(state, me)[0]
                          if state["stage"] == "mapa" and me is not None
                          and state["step"] < 32 and turn_at(state["speaker"], state["step"]) == me
                          else {}),
        "forced_placement": (legal_placements(state, me)[1]
                             if state["stage"] == "mapa" and me is not None
                             and state["step"] < 32 and turn_at(state["speaker"], state["step"]) == me
                             else False),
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
            raise HTTPException(409, "Wszyscy czterej gracze muszą zająć miejsce i wybrać rasę")
        if len({s["choice"] for s in state["seats"]}) != 4:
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
        if state["stage"] != "mapa" or state["step"] >= 32:
            raise HTTPException(409, "Nie trwa etap układania heksów")
        if turn_at(state["speaker"], state["step"]) != seat:
            raise HTTPException(403, "Teraz ruch ma inny gracz")
        if body.index in home_indices_for(state) or str(body.index) in state["placed"]:
            raise HTTPException(409, "To pole jest zajęte")
        ring = first_available_ring(state)
        if ring is None or POSITIONS[body.index]["ring"] != ring:
            raise HTTPException(409, "Wypełnij najpierw wewnętrzny pierścień")
        tile = next((t for t in state["hands"][seat] if t["id"] == body.tile_id), None)
        if tile is None:
            raise HTTPException(400, "Nie masz takiego heksu")
        if any(t["id"] == body.tile_id for t in state["placed"].values()):
            raise HTTPException(409, "Ten heks jest już na planszy")
        allowed, forced = legal_placements(state, seat)
        if body.index not in allowed.get(str(body.tile_id), []):
            issues = conflicts_at(state, official_tile(tile), body.index)
            explanation = "; ".join(issues) if issues else "Nieprawidłowy ruch"
            raise HTTPException(409, explanation + ". Wybierz inny heks lub pole; wyjątek jest dozwolony tylko gdy nie ma innej możliwości.")
        state["placed"][str(body.index)] = official_tile(tile)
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