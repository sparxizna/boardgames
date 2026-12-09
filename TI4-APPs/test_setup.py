"""Executable regression and end-to-end checks for the official PoK layouts.

Default: isolated SQLite and FastAPI TestClient; no production writes.
--live: explicitly opted-in, exactly three independent test rooms (3/4/5),
using the real HTTP API. The private library marker avoids recreating rooms.
"""
import json
import os
import secrets
import sys
import time
from collections import Counter, deque
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

# Independent transcription of the FLAT-TOP printed diagrams (LRR 2.0 p.6,
# checked against base Rules Reference p.3, PoK p.13-14 and p.12).
# q,r in printed orientation; ordered clockwise beginning at bottom.
DIAGRAM = {
    (3, "standard"): ([(0,3),(-3,0),(3,-3)], (6,2,24,28), [0,0,0]),
    (4, "standard"): ([(1,2),(-3,2),(-1,-2),(3,-2)], (5,3,32,37), [0,0,0,0]),
    (5, "standard"): ([(0,3),(-3,2),(-1,-2),(3,-3),(3,0)], (4,2,31,37), [2,0,0,2,4]),
    (5, "hyperlanes"): ([(0,3),(-3,3),(-3,0),(3,-3),(3,0)], (3,2,25,37), [0]*5),
    (6, "standard"): ([(0,3),(-3,3),(-3,0),(0,-3),(3,-3),(3,0)], (3,2,30,37), [0]*6),
    (6, "large"): ([(0,4),(-4,4),(-4,0),(0,-4),(4,-4),(4,0)], (6,3,54,61), [0]*6),
}
OUTER3 = [(0,3),(-3,0),(3,-3),(-2,-1),(2,-3),(-3,1),(3,-2),(-1,3),(1,2)]
LANE_DIAGRAM = {(0,-3):"86A",(-1,-2):"83A",(1,-3):"84A",(-1,-1):"88A",(1,-2):"87A",(0,-1):"85A"}


def rot(p):
    q,r=p
    return -r,q+r


def distance(a,b):
    q,r=a[0]-b[0],a[1]-b[1]
    return (abs(q)+abs(r)+abs(q+r))//2


def oracle_layout(s,n,variant):
    homes, (blue,red,total,num), tg = DIAGRAM[n,variant]
    pos={p["index"]:(p["q"],p["r"]) for p in s["positions"]}
    assert s["player_count"]==n and len(s["seats"])==n
    assert s["board_layout"]==variant and s["board_version"]==2
    assert s["total_tiles"]==total and len(pos)==num and len(set(pos.values()))==num
    assert s["blue_per_player"]==blue and s["red_per_player"]==red
    assert [pos[i] for i in s["home_indices"]]==list(map(rot,homes)), (n,variant,"wrong homes",s["home_indices"])
    assert s["trade_goods"]==tg
    radius=4 if variant=="large" else 3
    expected={(q,r) for q in range(-radius,radius+1) for r in range(-radius,radius+1)
              if distance((q,r),(0,0))<=radius}
    if n==3:
        expected={p for p in expected if distance(p,(0,0))<3 or p in set(map(rot,OUTER3))}
    assert set(pos.values())==expected, (n,variant,"wrong board shape")
    assert all(p["ring"]==distance(pos[p["index"]],(0,0)) for p in s["positions"])
    actual_lanes={pos[int(i)]:v["id"] for i,v in s["fixed_hyperlanes"].items()}
    assert actual_lanes==({rot(p):v for p,v in LANE_DIAGRAM.items()} if variant=="hyperlanes" else {})
    assert s["extra_red_count"]==int(n==5 and variant=="standard")
    assert all(distance(pos[i],(0,0))==radius for i in s["home_indices"])
    if n==4:
        assert all(distance(pos[i],pos[s["home_indices"][(j+1)%n]])==4
                   for j,i in enumerate(s["home_indices"]))
        assert all(sum(distance(pos[i],p)==1 for p in pos.values())==4 for i in s["home_indices"])
    return pos


def exercise(request,n,variant,library,name,mode="free"):
    lh={"X-Library-Token":library}
    def call(method,path,body=None,headers=None,expect=200):
        status,data=request(method,path,body,headers or {})
        assert status==expect, (method,path,"expected",expect,"got",status,data.get("detail"))
        return data
    created=call("POST","/api/rooms",{"table_name":name,"faction_mode":mode,
                  "player_count":n,"board_layout":variant,"vp_target":14 if variant=="large" else 10},lh,201)
    rid=created["room_id"]
    path="/api/rooms/"+rid
    admin={"X-Admin-Token":created["admin_token"]}
    print(f"CREATED {name}: /r/{rid}",flush=True)
    s=call("GET",path)
    pos=oracle_layout(s,n,variant)
    assert s["stage"]=="rasy" and s["step"]==0 and s["my_hand"] is None and s["my_options"] is None
    assert s["legal_targets"]=={} and s["extra_tile"] is None
    call("POST",path+"/start",headers=admin,expect=409)
    call("POST",path+"/start",expect=403)
    call("POST",path+"/claim",{"seat":n,"name":"Bad seat"},expect=422)
    tokens=[]
    hands=[]
    all_options=[]
    selected=[]
    for i in range(n):
        tok=call("POST",path+"/claim",{"seat":i,"name":f"TEST G{i+1}"})["seat_token"]
        h={"X-Seat-Token":tok}
        tokens.append(h)
        if i==0:
            call("POST",path+"/claim",{"seat":i,"name":"Duplicate"},expect=409)
            call("POST",path+"/faction",{"faction":"Nieistniejąca"},h,400)
        own=call("GET",path,headers=h)
        assert own["my_seat"]==i and own["my_hand"] is not None
        hand=own["my_hand"]
        assert Counter(t["type"] for t in hand)=={"blue":s["blue_per_player"],"red":s["red_per_player"]}
        hands.append(hand)
        options=own["my_options"]
        all_options+=options
        if mode=="random":
            assert len(options)==3
        else:
            assert len(options)==24-i
            if i:
                call("POST",path+"/faction",{"faction":selected[0]},h,409)
        # Ordinary homeworlds and Creuss in one test; Empyrean in deterministic unit checks.
        faction=next((x for x in options if x!="Empirianie"),options[0])
        selected.append(faction)
        call("POST",path+"/faction",{"faction":faction},h)
    all_ids=[t["id"] for hand in hands for t in hand]
    assert len(set(all_ids))==len(all_ids)
    if mode=="random":
        assert len(set(all_options))==3*n
    call("POST",path+"/start",headers=admin)
    s=call("GET",path)
    assert s["stage"]=="mapa" and s["turn"]==s["speaker"]
    call("POST",path+"/claim",{"seat":0,"name":"Late claim"},expect=409)
    call("POST",path+"/faction",{"faction":selected[0]},tokens[0],409)
    call("POST",path+"/release",{"seat":0},admin,409)
    call("POST",path+"/reset",headers=admin,expect=409)
    speaker=s["speaker"]
    total=s["total_tiles"]
    extra=s["extra_red_count"]
    if extra:
        assert s["extra_pending"] and s["extra_tile"]["type"]=="red"
        assert s["extra_tile"]["id"] not in all_ids
    fixed={0,*s["home_indices"],*map(int,s["fixed_hyperlanes"])}
    remaining=set(pos)-fixed
    placed={}
    ring={p["index"]:p["ring"] for p in s["positions"]}
    blocked_count=forced_count=0
    for step in range(total):
        regular=step-extra
        # Independently calculate order as alternating full clockwise and reverse passes.
        seq=list(range(n)) if (regular//n)%2==0 else list(reversed(range(n)))
        expected=speaker if regular<0 else (speaker+seq[regular%n])%n
        own=call("GET",path,headers=tokens[expected])
        assert own["step"]==step and own["turn"]==expected
        active=min(ring[i] for i in remaining)
        assert own["active_ring"]==active
        legal=own["legal_targets"]
        choices=[(int(t),idx) for t,indices in legal.items() for idx in indices]
        assert choices, (n,variant,step,"deadlock")
        assert all(idx in remaining and ring[idx]==active for _,idx in choices)
        expected_hand=[t for t in hands[expected] if t["id"] not in {x["id"] for x in placed.values()}]
        if regular<0:
            expected_hand=[own["extra_tile"]]
            assert set(legal)=={str(own["extra_tile"]["id"])}
            call("POST",path+"/place",{"index":choices[0][1],"tile_id":hands[expected][0]["id"]},tokens[expected],400)
        assert set(legal)=={str(t["id"]) for t in expected_hand}
        # Independent oracle for ALL ordinary physical placement restrictions.
        if variant!="hyperlanes":
            def conflict(t,idx):
                neighbors=[x for i,x in placed.items() if distance(pos[idx],pos[i])==1]
                if "Empirianie" in selected and distance(pos[idx],pos[s["home_indices"][selected.index("Empirianie")]])==1:
                    neighbors.append({"anomalies":["Mgławica"],"wormholes":[]})
                return any((t["anomalies"] and x["anomalies"]) or set(t["wormholes"])&set(x["wormholes"]) for x in neighbors)
            candidates=[(t["id"],idx) for t in expected_hand for idx in remaining if ring[idx]==active]
            clean={(t["id"],idx) for t in expected_hand for idx in remaining if ring[idx]==active and not conflict(t,idx)}
            assert set(choices)==(clean or set(candidates)), (n,variant,step,"wrong legal moves")
            assert own["forced_placement"]==(not bool(clean))
            illegal=next((p for p in candidates if p not in set(choices)),None)
            if illegal and blocked_count<2:
                call("POST",path+"/place",{"tile_id":illegal[0],"index":illegal[1]},tokens[expected],409)
                blocked_count+=1
        forced_count+=int(own["forced_placement"])
        # Prefer anomalies early, to exercise the restrictions even in random drafts.
        by_id={t["id"]:t for t in expected_hand}
        tid,idx=sorted(choices,key=lambda p:(-bool(by_id[p[0]]["anomalies"]),-bool(by_id[p[0]]["wormholes"]),p[1],p[0]))[0]
        if step==0:
            body={"tile_id":tid,"index":idx}
            call("POST",path+"/place",body,tokens[(expected+1)%n],403)
            call("POST",path+"/place",{"tile_id":tid,"index":s["home_indices"][0]},tokens[expected],409)
            later=next(i for i in remaining if ring[i]>active)
            call("POST",path+"/place",{"tile_id":tid,"index":later},tokens[expected],409)
            call("POST",path+"/place",{"tile_id":9999,"index":idx},tokens[expected],400)
            if n==3:
                omitted=next(i for i in range(1,37) if i not in pos)
                call("POST",path+"/place",{"tile_id":tid,"index":omitted},tokens[expected],409)
            if s["fixed_hyperlanes"]:
                call("POST",path+"/place",{"tile_id":tid,"index":int(next(iter(s["fixed_hyperlanes"])))},tokens[expected],409)
        call("POST",path+"/place",{"tile_id":tid,"index":idx},tokens[expected])
        placed[idx]=by_id[tid]
        remaining.remove(idx)
        if step==0:
            call("POST",path+"/place",{"tile_id":tid,"index":idx},tokens[expected],409 if extra else 403)
    done=call("GET",path)
    assert done["stage"]=="done" and done["step"]==total and done["turn"] is None
    assert len(done["placed"])==total and not remaining
    assert set(map(int,done["placed"]))==set(placed)
    assert len({x["id"] for x in done["placed"].values()})==total
    assert all(x=={"blue":0,"red":0} for x in done["remaining_by_color"])
    assert len(done["placement_history"])==total
    assert [m["ring"] for m in done["placement_history"]]==sorted(m["ring"] for m in done["placement_history"])
    assert sum(m["extra"] for m in done["placement_history"])==extra
    assert Counter(m["seat"] for m in done["placement_history"])=={i:s["blue_per_player"]+s["red_per_player"]+(extra if i==speaker else 0) for i in range(n)}
    call("POST",path+"/place",{"tile_id":tid,"index":idx},tokens[expected],409)
    history=call("GET","/api/table-history",headers=lh)["tables"]
    assert sum(t["id"]==rid and t["stage"]=="done" and t["step"]==total for t in history)==1
    assert rid not in [t["id"] for t in call("GET","/api/table-history",headers={"X-Library-Token":secrets.token_hex(32)})["tables"]]
    print(f"PASS {name}: /r/{rid} - {total}/{total} tiles, geometry, hands, order, negative actions, history; blocked adjacency samples={blocked_count}, forced exceptions={forced_count}",flush=True)
    return rid


def unit_checks():
    from app import generate_state, conflicts_at, legal_placements, TILES_BY_ID, official_tile
    from galaxy import (POSITIONS, board_neighbors, neighbors_for, layout_metadata, home_indices_for)
    # Independent deterministic edge cases: ordinary homes legal, Empyrean
    # conservative restriction, two planet-bearing red anomalies, wormholes,
    # matching wormholes distant, different wormholes adjacent, forced exception.
    s=generate_state(player_count=4,faction_mode="free")
    s["seats"][0]["choice"]="Federacja Sol"
    home=home_indices_for(s)[0]
    neighbor=next(iter(neighbors_for(s,home)))
    assert not conflicts_at(s,TILES_BY_ID[43],neighbor)
    s["seats"][0]["choice"]="Empirianie"
    assert conflicts_at(s,TILES_BY_ID[43],neighbor)
    assert not conflicts_at(s,TILES_BY_ID[19],neighbor)
    s["seats"][0]["choice"]="Federacja Sol"
    s["placed"]={"1":TILES_BY_ID[67]}
    assert conflicts_at(s,TILES_BY_ID[68],2)
    assert not conflicts_at(s,TILES_BY_ID[19],2)
    assert not conflicts_at(s,TILES_BY_ID[43],4)
    s["placed"]={"1":TILES_BY_ID[25]}
    assert conflicts_at(s,TILES_BY_ID[40],2)
    assert not conflicts_at(s,TILES_BY_ID[26],2)
    assert not conflicts_at(s,TILES_BY_ID[40],4)
    s["placed"]={str(i):TILES_BY_ID[43] for i in range(1,6)}
    s["hands"][0]=[TILES_BY_ID[68],TILES_BY_ID[19]]
    allowed,forced=legal_placements(s,0)
    assert allowed=={"68":[],"19":[6]} and not forced
    s["hands"][0]=[TILES_BY_ID[68]]
    assert legal_placements(s,0)==({"68":[6]},True)
    # Hyperlane connections from the actual PoK p.14 formation.
    # Ring 1 has five systems, the two sides of the removed sector connect.
    graph=board_neighbors(5,"hyperlanes")
    assert len(graph[0])==5 and 13 in graph[11] and 15 in graph[13] and 30 in graph[26]
    def graph_distance(a,b):
        seen={a}
        queue=deque([(a,0)])
        while queue:
            i,d=queue.popleft()
            if i==b:return d
            for j in graph[i]-seen:
                seen.add(j);queue.append((j,d+1))
        raise AssertionError("disconnected graph")
    h=generate_state(player_count=5,board_layout="hyperlanes")
    homes=home_indices_for(h)
    assert all(graph_distance(0,i)==3 and len(graph[i])==3 for i in homes)
    assert all(graph_distance(i,homes[(j+1)%5])==3 for j,i in enumerate(homes))
    h["placed"]={"26":TILES_BY_ID[67]}
    assert conflicts_at(h,TILES_BY_ID[68],30)
    # Old rooms remain unchanged: the old two corner seats are not moved.
    old=generate_state(player_count=4)
    old["home_indices"]=[19,33,28,24]
    old.pop("board_version")
    old.pop("board_layout")
    assert layout_metadata(old)["home_indices"]==[19,33,28,24]
    assert layout_metadata(old)["total_tiles"]==32
    print("PASS deterministic anomaly/wormhole/forced-exception, hyperlane topology and legacy geometry",flush=True)


def local():
    from fastapi.testclient import TestClient
    from app import app
    unit_checks()
    client=TestClient(app)
    def request(method,path,body,headers):
        r=client.request(method,path,json=body,headers=headers)
        return r.status_code,r.json()
    key=secrets.token_hex(32)
    for n,variant in DIAGRAM:
        exercise(request,n,variant,key,f"LOCAL {n} {variant}",mode="random" if n%2==0 else "free")
    print("ALL ISOLATED API TESTS PASSED (six configurations)",flush=True)


def live():
    # The key is set explicitly for this one test batch, never in the repository.
    key=os.environ.get("TI4_SMOKE_KEY","")
    if len(key)!=64:
        raise RuntimeError("Missing opt-in test batch key")
    origin="http://127.0.0.1:"+os.environ.get("PORT","10000")
    def request(method,path,body,headers):
        data=json.dumps(body).encode() if body is not None else None
        req=Request(origin+path,data=data,headers={**headers,**({"Content-Type":"application/json"} if data is not None else {})},method=method)
        try:
            with urlopen(req,timeout=30) as resp:
                return resp.status,json.loads(resp.read())
        except HTTPError as exc:
            return exc.code,json.loads(exc.read())
    for i in range(90):
        try:
            if request("GET","/health",None,{})[0]==200:
                break
        except (URLError,TimeoutError,ConnectionError):
            pass
        time.sleep(1)
    else:
        raise RuntimeError("Live service never became healthy")
    status,data=request("GET","/api/table-history",None,{"X-Library-Token":key})
    assert status==200
    existing={t["table_name"]:t for t in data["tables"]}
    # Never recreate a table on a restart, even if a test was interrupted.
    failures=[]
    for n in (3,4,5):
        name=f"TEST PoK {n} graczy"
        if name in existing:
            t=existing[name]
            print(f"SKIP existing test room {name}: /r/{t['id']} ({t['stage']})",flush=True)
            if t["stage"]!="done":
                failures.append(name+" incomplete after earlier run")
            continue
        try:
            exercise(request,n,"standard",key,name,mode="random" if n==4 else "free")
        except Exception as exc:
            print(f"FAIL {name}: {type(exc).__name__}: {exc}",flush=True)
            failures.append(name)
    status,data=request("GET","/api/table-history",None,{"X-Library-Token":key})
    assert status==200 and len(data["tables"])==3, "Expected exactly three test rooms"
    if failures:
        raise RuntimeError("Failed live smoke checks: "+", ".join(failures))
    print("ALL THREE LIVE TABLES PASSED",flush=True)


if __name__=="__main__":
    if "--live" in sys.argv:
        live()
    else:
        assert not os.environ.get("DATABASE_URL"), "Local tests must never run on production DB"
        local()
