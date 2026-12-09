"""Official TI4 + PoK random galaxy templates (LRR 2.0 pp.4-6, PoK pp.9,12-14).

Indices 0..36 are deliberately identical to the legacy four-player application.
The coordinates in the printed flat-top diagram are rotated into the app's
pointy-top orientation. No saved room is migrated.
"""
from functools import lru_cache

DIRECTIONS = ((1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1))


def make_positions():
    result = [{"q": 0, "r": 0, "ring": 0}]
    for radius in range(1, 5):
        q, r = -radius, radius
        for dq, dr in DIRECTIONS:
            for _ in range(radius):
                result.append({"q": q, "r": r, "ring": radius})
                q += dq
                r += dr
    return result


POSITIONS = make_positions()
POS_INDEX = {(p["q"], p["r"]): i for i, p in enumerate(POSITIONS)}
LEGACY_HOME_INDICES = [19, 24, 28, 33]

# G1 through Gn are CLOCKWISE in the frontend orientation.
# 3P ring 3: three clusters of three tiles, including the home.
THREE_OUTER = (19, 20, 24, 25, 26, 30, 31, 32, 36)
# 5P hyperlanes: the fixed arrangement from the premade 5P map,
# PoK p.14 (north-facing), rotated into app orientation. All routes
# use axial direction indices above; art angle is relative to flat-top art.
HYPERLANES = {
    28: {"id": "86A", "rotation": 210, "connections": ((3, 5),)},
    29: {"id": "83A", "rotation": 210, "connections": ((3, 0),)},
    27: {"id": "84A", "rotation": 210, "connections": ((2, 5),)},
    14: {"id": "88A", "rotation": 210, "connections": ((0, 4), (0, 3), (0, 2))},
    12: {"id": "87A", "rotation": 210, "connections": ((2, 4), (2, 5), (2, 0))},
    4: {"id": "85A", "rotation": 210, "connections": ((3, 5),)},
}

LAYOUTS = {
    (3, "standard"): dict(indices=tuple(range(19)) + THREE_OUTER, homes=(19, 31, 25), blue=6, red=2, extra=0, trade_goods=(0, 0, 0)),
    (4, "standard"): dict(indices=tuple(range(37)), homes=(20, 33, 29, 24), blue=5, red=3, extra=0, trade_goods=(0, 0, 0, 0)),
    (5, "standard"): dict(indices=tuple(range(37)), homes=(19, 33, 29, 25, 22), blue=4, red=2, extra=1, trade_goods=(2, 0, 0, 2, 4)),
    (5, "hyperlanes"): dict(indices=tuple(range(37)), homes=(19, 34, 31, 25, 22), blue=3, red=2, extra=0, trade_goods=(0, 0, 0, 0, 0)),
    (6, "standard"): dict(indices=tuple(range(37)), homes=(19, 34, 31, 28, 25, 22), blue=3, red=2, extra=0, trade_goods=(0, 0, 0, 0, 0, 0)),
    (6, "large"): dict(indices=tuple(range(61)), homes=(37, 57, 53, 49, 45, 41), blue=6, red=3, extra=0, trade_goods=(0, 0, 0, 0, 0, 0)),
}


def config_for(state):
    return LAYOUTS[(len(state["seats"]), state.get("board_layout", "standard"))]


def home_indices_for(state):
    return state.get("home_indices", LEGACY_HOME_INDICES)


def fixed_lanes_for(state):
    return HYPERLANES if state.get("board_layout") == "hyperlanes" else {}


def draft_indices_for(state):
    return tuple(i for i in config_for(state)["indices"]
                 if i != 0 and i not in home_indices_for(state) and i not in fixed_lanes_for(state))


def total_tiles_for(state):
    return len(draft_indices_for(state))


def extra_pending(state):
    return state.get("extra_tile") is not None and state["step"] == 0


def turn_at(speaker, step, count=4):
    m = step % (2 * count)
    return (speaker + (m if m < count else 2 * count - 1 - m)) % count


def turn_for(state, step=None):
    if step is None:
        step = state["step"]
    if state.get("extra_tile") is not None:
        if step == 0:
            return state["speaker"]
        step -= 1
    return turn_at(state["speaker"], step, len(state["seats"]))


def first_available_ring(state):
    if extra_pending(state):
        return 1
    return next((POSITIONS[i]["ring"] for i in draft_indices_for(state)
                 if str(i) not in state["placed"]), None)


def adjacent_index(index, direction):
    p = POSITIONS[index]
    dq, dr = DIRECTIONS[direction]
    return POS_INDEX.get((p["q"] + dq, p["r"] + dr))


@lru_cache(maxsize=6)
def board_neighbors(count, layout):
    """Physical and connected hyperlane adjacency, NOT wormhole teleportation.

    Same-type wormholes may coexist on distant tiles; treating the wormhole
    connection itself as an illegal placement would prohibit every pair.
    """
    cfg = LAYOUTS[(count, layout)]
    included = set(cfg["indices"])
    lanes = HYPERLANES if layout == "hyperlanes" else {}
    systems = included - set(lanes)

    def follow(index, direction, visited):
        neighbor = adjacent_index(index, direction)
        if neighbor not in included:
            return set()
        if neighbor not in lanes:
            return {neighbor}
        incoming = (direction + 3) % 6
        key = (neighbor, incoming)
        if key in visited:
            return set()
        out = set()
        for a, b in lanes[neighbor]["connections"]:
            if a == incoming:
                out.update(follow(neighbor, b, visited | {key}))
            elif b == incoming:
                out.update(follow(neighbor, a, visited | {key}))
        return out

    neighbors = {}
    for i in systems:
        joined = set()
        for d in range(6):
            joined.update(follow(i, d, set()))
        neighbors[i] = frozenset(joined - {i})
    assert all(i in neighbors[j] for i, adj in neighbors.items() for j in adj)
    return neighbors


def neighbors_for(state, index):
    return board_neighbors(len(state["seats"]), state.get("board_layout", "standard")).get(index, frozenset())


def layout_metadata(state):
    cfg = config_for(state)
    lanes = fixed_lanes_for(state)
    return {
        "player_count": len(state["seats"]),
        "board_layout": state.get("board_layout", "standard"),
        "board_version": state.get("board_version", 1),
        "positions": [{"index": i, **POSITIONS[i]} for i in cfg["indices"]],
        "home_indices": home_indices_for(state),
        "fixed_hyperlanes": {str(i): dict(v) for i, v in lanes.items()},
        "trade_goods": list(cfg["trade_goods"]),
        "total_tiles": total_tiles_for(state),
        "blue_per_player": cfg["blue"],
        "red_per_player": cfg["red"],
        "extra_red_count": cfg["extra"],
        "vp_target": state.get("vp_target"),
    }


for (count, variant), cfg in LAYOUTS.items():
    lanes = HYPERLANES if variant == "hyperlanes" else {}
    assert len(set(cfg["indices"])) == len(cfg["indices"])
    assert len(set(cfg["homes"])) == count
    assert set(cfg["homes"]) <= set(cfg["indices"])
    assert not set(cfg["homes"]) & set(lanes)
    assert len(cfg["indices"]) == 1 + count + len(lanes) + count * (cfg["blue"] + cfg["red"]) + cfg["extra"]
    assert cfg["red"] * count + cfg["extra"] <= 18
    assert cfg["blue"] * count <= 36
    board_neighbors(count, variant)
