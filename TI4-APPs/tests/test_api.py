"""Run against a temporary running server: TI4_TEST_URL=http://127.0.0.1:8894 python tests/test_api.py"""
import concurrent.futures
import sqlite3
import json
import os
import sys
import tempfile
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("TI4_DB_PATH", os.path.join(tempfile.gettempdir(), "ti4_api_tests.sqlite"))
from app import POSITIONS, HOME_INDICES, LEGACY_HOME_INDICES, TILE_CATALOG, TILES_BY_ID, NEIGHBORS, conflicts_at, legal_placements, DB_PATH, home_indices_for, generate_state, placement_history

BASE = os.environ.get("TI4_TEST_URL", "http://127.0.0.1:8894")

def api(path, method="GET", headers=None, data=None):
    return requests.request(method, BASE + path, headers=headers, json=data, timeout=7)

# Historię odczytujemy z kolejności dodawania heksów, nie sortujemy pól mapy.
_demo_state = {
    "speaker": 1,
    "seats": [{"name": "A"}, {"name": "B"}, {"name": "C"}, {"name": "D"}],
    "placed": {"6": TILES_BY_ID[68], "4": TILES_BY_ID[38], "2": TILES_BY_ID[43]},
}
_demo_history = placement_history(_demo_state)
assert [event["index"] for event in _demo_history] == [6, 4, 2]
assert [event["seat"] for event in _demo_history] == [1, 2, 3]
assert [event["tile_id"] for event in _demo_history] == [68, 38, 43]
assert [event["player"] for event in _demo_history] == ["B", "C", "D"]
assert all(event["ring"] == POSITIONS[event["index"]]["ring"] for event in _demo_history)

# Weryfikacja poprawności i kompletności katalogu mapy.
assert len(TILE_CATALOG) == 54
assert sum(tile["type"] == "blue" for tile in TILE_CATALOG) == 36
assert sum(tile["type"] == "red" for tile in TILE_CATALOG) == 18
assert len({tile["id"] for tile in TILE_CATALOG}) == 54
assert TILES_BY_ID[19]["planets"][0]["specialties"] == ["cybernetyka"]
assert TILES_BY_ID[27]["planets"][0]["name"] == "New Albion"
assert TILES_BY_ID[27]["resources"] == 4 and TILES_BY_ID[27]["influence"] == 2
assert TILES_BY_ID[66]["name"] == "Kres Nadziei" and TILES_BY_ID[66]["legendary"]
assert TILES_BY_ID[67]["anomalies"] == ["Szczelina grawitacyjna"]
assert TILES_BY_ID[68]["planets"][0]["name"] == "Everra"
assert TILES_BY_ID[79]["wormholes"] == ["alfa"]
assert len(api("/api/tiles").json()) == 54
assert HOME_INDICES == [19,33,28,24]
assert home_indices_for(generate_state()) == HOME_INDICES
assert home_indices_for({}) == LEGACY_HOME_INDICES
from app import first_available_ring
legacy = {"placed": {str(i): TILES_BY_ID[46] for i in range(1,19)}, "hands": [[],[],[],[]]}
assert first_available_ring(legacy) == 3
assert first_available_ring({**legacy, "home_indices": HOME_INDICES}) == 3
# Kolejność G1 -> G2 -> G3 -> G4 na widoku planszy jest zgodna z kierunkiem zegara.
import math
angles = [math.atan2(POSITIONS[i]["r"] * 1.5,
                     math.sqrt(3) * (POSITIONS[i]["q"] + POSITIONS[i]["r"] / 2))
          for i in HOME_INDICES]
assert all(0 < ((angles[(i+1)%4]-angles[i])%(2*math.pi)) < math.pi for i in range(4))

# Reguły budowania galaktyki - Living Rules Reference 2.0, s. 5.
assert set(NEIGHBORS[0]) == set(range(1, 7))
assert all(i in NEIGHBORS[j] for i, near in enumerate(NEIGHBORS) for j in near)

def rule_state(placed, hand):
    return {
        "placed": {str(idx): TILES_BY_ID[tile] for idx, tile in placed.items()},
        "hands": [[TILES_BY_ID[tile] for tile in hand], [], [], []],
    }

neighbor = next(i for i in NEIGHBORS[1] if POSITIONS[i]["ring"] == 1)
not_neighbor = next(i for i in range(1, 7) if i not in NEIGHBORS[1] and i != 1)
assert conflicts_at(rule_state({1:41}, [42]), TILES_BY_ID[42], neighbor)
assert not conflicts_at(rule_state({1:41}, [42]), TILES_BY_ID[42], not_neighbor)
assert conflicts_at(rule_state({1:68}, [67]), TILES_BY_ID[67], neighbor)  # anomalia z planetą
assert not conflicts_at(rule_state({1:46}, [42]), TILES_BY_ID[42], neighbor)  # pusty czerwony to nie anomalia
assert conflicts_at(rule_state({1:39}, [79]), TILES_BY_ID[79], neighbor)  # alfa-alfa
assert not conflicts_at(rule_state({1:39}, [40]), TILES_BY_ID[40], neighbor)  # alfa-beta

restricted = rule_state({1:41}, [42, 46])
legal, forced = legal_placements(restricted, 0)
assert not forced and neighbor not in legal["42"] and not_neighbor in legal["42"]
assert neighbor in legal["46"]

# Gdy jedyne dostępne pole graniczy z anomalią, a jest jeszcze inny
# dozwolony heks, to nie zezwalaj na wyjątek.
almost_full = rule_state({1:41, 2:46, 3:47, 4:48, 5:49}, [42, 50])
legal, forced = legal_placements(almost_full, 0)
assert not forced and legal["42"] == [] and legal["50"] == [6]
# Jeśli gracz nie ma żadnego ruchu bez naruszenia, wyjątek działa.
forced_state = rule_state({1:41, 2:46, 3:47, 4:48, 5:49}, [42])
legal, forced = legal_placements(forced_state, 0)
assert forced and legal["42"] == [6]

r = api("/api/rooms", "POST")
assert r.status_code == 201, r.text
room = r.json()["room_id"]
admin_token = r.json()["admin_token"]
path = f"/api/rooms/{room}"
admin = {"X-Admin-Token": admin_token}

def getseat(token=None):
    return api(path, headers={"X-Seat-Token":token} if token else {}).json()

assert getseat()["my_options"] is None
assert getseat()["is_admin"] is False
assert getseat()["my_hand"] is None
assert getseat()["remaining_by_color"] == [{"blue": 5, "red": 3} for _ in range(4)]

# Same seat raced from two separate browsers must be granted only once.
def claim(idx, name):
    return api(path+"/claim", "POST", data={"seat":idx,"name":name})

with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    responses = list(pool.map(lambda n:claim(0,n), ["Alice", "Bob"]))
assert sorted(x.status_code for x in responses) == [200,409]
tokens = [next(x.json()["seat_token"] for x in responses if x.status_code==200)]
for i in range(1,4):
    res = claim(i, f"Gracz {i+1}")
    assert res.status_code == 200, res.text
    tokens.append(res.json()["seat_token"])

# Wrong user must not view other players' random factions.
assert getseat()["my_options"] is None
assert getseat(tokens[0])["my_options"]
assert getseat(tokens[0])["my_seat"] == 0
assert getseat(tokens[1])["my_seat"] == 1
assert api(path+"/faction", "POST",data={"faction":"Arborec"}).status_code==403
assert api(path+"/start", "POST").status_code==403

for i in range(4):
    my = getseat(tokens[i])
    assert len(my["my_options"]) == 3
    assert len(my["my_hand"]) == 8
    assert my["remaining_by_color"][i] == {"blue": 5, "red": 3}
    assert sum(t["type"] == "blue" for t in my["my_hand"]) == 5
    assert sum(t["type"] == "red" for t in my["my_hand"]) == 3
    assert all("planets" in t and "resources" in t and "influence" in t for t in my["my_hand"])
    r=api(path+"/faction", "POST", headers={"X-Seat-Token":tokens[i]},data={"faction":my["my_options"][0]})
    assert r.status_code==200,r.text

r=api(path+"/start", "POST", headers=admin)
assert r.status_code==200,r.text
assert getseat()["stage"] == "mapa"
assert getseat()["placement_history"] == []
assert getseat()["home_indices"] == HOME_INDICES

for step in range(32):
    st=getseat()
    i=st["turn"]
    view=getseat(tokens[i])
    placed_ids={t["id"] for t in view["placed"].values()}
    tile=next(t for t in view["my_hand"] if t["id"] not in placed_ids and view["legal_targets"].get(str(t["id"])))
    idx=view["legal_targets"][str(tile["id"])][0]
    ring=POSITIONS[idx]["ring"]
    if step==0:
        bad=api(path+"/place", "POST", headers={"X-Seat-Token":tokens[(i+1)%4]},data={"index":idx,"tile_id":tile["id"]})
        assert bad.status_code==403,bad.text
        bad_ring=next(j for j in range(1,37) if POSITIONS[j]["ring"]==3 and j not in HOME_INDICES)
        bad=api(path+"/place", "POST", headers={"X-Seat-Token":tokens[i]},data={"index":bad_ring,"tile_id":tile["id"]})
        assert bad.status_code==409,bad.text
    before_counts = getseat()["remaining_by_color"]
    good=api(path+"/place", "POST", headers={"X-Seat-Token":tokens[i]},data={"index":idx,"tile_id":tile["id"]})
    assert good.status_code==200,(step,i,good.text)
    after = getseat()
    after_counts = after["remaining_by_color"]
    assert len(after_counts) == 4
    for other in range(4):
        for color in ("blue", "red"):
            expected = before_counts[other][color] - int(other == i and tile["type"] == color)
            assert after_counts[other][color] == expected, (step,i,other,color,expected,after_counts[other][color])
        assert after["remaining"][other] == sum(after_counts[other].values())
    last_move = getseat()["placement_history"][-1]
    assert (last_move["move"], last_move["seat"], last_move["tile_id"], last_move["index"]) == (step+1, i, tile["id"], idx)

complete=getseat()
assert complete["stage"]=="done"
assert complete["step"]==32
assert len(complete["placed"])==32
assert len(complete["placement_history"])==32
assert all("planets" in t and "wormholes" in t for t in complete["placed"].values())
assert sum(complete["remaining"])==0
assert complete["remaining_by_color"] == [{"blue": 0, "red": 0} for _ in range(4)]
assert api(path+"/place", "POST",headers={"X-Seat-Token":tokens[0]},data={"index":1,"tile_id":19}).status_code==409

# Reset must retain reservations but draw fresh factions.
r=api(path+"/reset", "POST",headers=admin)
assert r.status_code==200,r.text
again=getseat(tokens[0])
assert again["stage"]=="rasy" and again["my_seat"]==0 and again["step"]==0
assert again["placement_history"] == []
assert again["remaining_by_color"] == [{"blue": 5, "red": 3} for _ in range(4)]
assert sum(s["claimed"] for s in again["seats"])==4

# API must enforce rules, not just draw disabled highlights in browser.
mock_room = api("/api/rooms", "POST").json()["room_id"]
mock_token = api(f"/api/rooms/{mock_room}/claim", "POST",
                 data={"seat": 0, "name": "Test API"}).json()["seat_token"]
with sqlite3.connect(DB_PATH) as db:
    st = json.loads(db.execute("SELECT state FROM rooms WHERE id = ?", (mock_room,)).fetchone()[0])
    st.update(stage="mapa", speaker=3, step=1,
              placed={"1": TILES_BY_ID[41]},
              hands=[[TILES_BY_ID[42], TILES_BY_ID[46]], [], [], []])
    db.execute("UPDATE rooms SET state = ? WHERE id = ?",
               (json.dumps(st, ensure_ascii=False), mock_room))
base = f"/api/rooms/{mock_room}"
view = api(base, headers={"X-Seat-Token": mock_token}).json()
assert view["turn"] == 0
assert neighbor not in view["legal_targets"]["42"]
assert neighbor in view["legal_targets"]["46"]
invalid = api(base + "/place", "POST", headers={"X-Seat-Token": mock_token},
              data={"tile_id": 42, "index": neighbor})
assert invalid.status_code == 409, invalid.text
assert "anomaliami" in invalid.text
assert api(base + "/place", "POST", headers={"X-Seat-Token": mock_token},
           data={"tile_id": 46, "index": neighbor}).status_code == 200

print("PASS: galaxy placement rules, forced exception, 32-hex legal draft, room reservations, privacy, turn locks, reset")