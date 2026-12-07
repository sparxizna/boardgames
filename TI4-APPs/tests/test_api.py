"""Run against a temporary running server: TI4_TEST_URL=http://127.0.0.1:8894 python tests/test_api.py"""
import concurrent.futures
import os
import sys
import tempfile
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
os.environ.setdefault("TI4_DB_PATH", os.path.join(tempfile.gettempdir(), "ti4_api_tests.sqlite"))
from app import POSITIONS, HOME_INDICES, TILE_CATALOG, TILES_BY_ID

BASE = os.environ.get("TI4_TEST_URL", "http://127.0.0.1:8894")

def api(path, method="GET", headers=None, data=None):
    return requests.request(method, BASE + path, headers=headers, json=data, timeout=7)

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
    assert sum(t["type"] == "blue" for t in my["my_hand"]) == 5
    assert sum(t["type"] == "red" for t in my["my_hand"]) == 3
    assert all("planets" in t and "resources" in t and "influence" in t for t in my["my_hand"])
    r=api(path+"/faction", "POST", headers={"X-Seat-Token":tokens[i]},data={"faction":my["my_options"][0]})
    assert r.status_code==200,r.text

r=api(path+"/start", "POST", headers=admin)
assert r.status_code==200,r.text
assert getseat()["stage"] == "mapa"

for step in range(32):
    st=getseat()
    i=st["turn"]
    view=getseat(tokens[i])
    placed_ids={t["id"] for t in view["placed"].values()}
    tile=next(t for t in view["my_hand"] if t["id"] not in placed_ids)
    ring=next(POSITIONS[idx]["ring"] for idx in range(1,37) if idx not in HOME_INDICES and str(idx) not in view["placed"])
    idx=next(idx for idx in range(1,37) if idx not in HOME_INDICES and str(idx) not in view["placed"] and POSITIONS[idx]["ring"]==ring)
    if step==0:
        bad=api(path+"/place", "POST", headers={"X-Seat-Token":tokens[(i+1)%4]},data={"index":idx,"tile_id":tile["id"]})
        assert bad.status_code==403,bad.text
        bad_ring=next(j for j in range(1,37) if POSITIONS[j]["ring"]==3 and j not in HOME_INDICES)
        bad=api(path+"/place", "POST", headers={"X-Seat-Token":tokens[i]},data={"index":bad_ring,"tile_id":tile["id"]})
        assert bad.status_code==409,bad.text
    good=api(path+"/place", "POST", headers={"X-Seat-Token":tokens[i]},data={"index":idx,"tile_id":tile["id"]})
    assert good.status_code==200,(step,i,good.text)

complete=getseat()
assert complete["stage"]=="done"
assert complete["step"]==32
assert len(complete["placed"])==32
assert all("planets" in t and "wormholes" in t for t in complete["placed"].values())
assert sum(complete["remaining"])==0
assert api(path+"/place", "POST",headers={"X-Seat-Token":tokens[0]},data={"index":1,"tile_id":19}).status_code==409

# Reset must retain reservations but draw fresh factions.
r=api(path+"/reset", "POST",headers=admin)
assert r.status_code==200,r.text
again=getseat(tokens[0])
assert again["stage"]=="rasy" and again["my_seat"]==0 and again["step"]==0
assert sum(s["claimed"] for s in again["seats"])==4

print("PASS: room, private options, concurrent claim, 4 faction choices, 32-hex draft, turn locks, persistence, reset")