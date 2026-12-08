"""比較相手の盤・局面・手を、こちらのエンジン（game.Game）に写す表（R-010）。

比較相手のモジュールは import せず、届いた JSON
（docs/EXPERIMENTS.md 2026-12-05 R-015 の形）だけから作る。

- 盤: 六角形は立方体座標 (x, y, z)。こちらの軸座標 (q, r) とは q = x・r = z で重なる。
  頂点（node）の番号は、陸の六角形を id の順に見て、角を 北→北東→南東→南→南西→北西 の順に
  まだ番号の無いものへ 0 から振ったもの。辺は頂点の番号2つ。この並べ方は記録した4局の
  道・建物・産出がすべてこちらの盤と合うことで確かめた（tests/test_bridge_map.py）。
- 港: 港の六角形の座標と、陸を向く向き（BASE の盤では決まっている）から、こちらの辺を求める。
- 局面: decide の state から Game を作る。ほかの人の資源は枚数しか見えないので、
  action_records（出目・建設・交換・捨て札・盗賊）を頭から数え直して推す。盗まれた札が見えないときは、
  盗まれた人の手札の割合で分け（期待値）、最後に見えている枚数に合うよう整数に丸める。
- 手: 相手の手 [色, 種類, 値] ⇔ こちらの手 tuple。盗賊は相手は「置き場＋奪う相手」で1手、
  こちらは robber → steal の2手なので、こちらの AI に2回聞いて1つにまとめる。
"""

from __future__ import annotations

import math
import random
from typing import Any

from .board import (
    BRICK,
    DESERT,
    GENERIC,
    GRAIN,
    HEX_COORDS,
    ORE,
    TOPO,
    WOOD,
    WOOL,
    Layout,
)
from .game import (
    DEV_DECK,
    DISCARD,
    FREE_ROAD,
    KNIGHT,
    MAIN,
    MAX_CITIES,
    MAX_ROADS,
    MAX_SETTLEMENTS,
    MONOPOLY,
    PLENTY,
    PRE_ROLL,
    ROAD_BUILDING,
    ROBBER,
    SETUP_ROAD,
    SETUP_SETTLE,
    STEAL,
    VP_CARD,
    Game,
)

RES_IN = {"WOOD": WOOD, "BRICK": BRICK, "SHEEP": WOOL, "WHEAT": GRAIN, "ORE": ORE}
RES_OUT = {v: k for k, v in RES_IN.items()}
RES_KEYS = (
    "WOOD",
    "BRICK",
    "SHEEP",
    "WHEAT",
    "ORE",
)  # player_state の並び（こちらの資源の番号と同じ順）
DEV_IN = {
    "KNIGHT": KNIGHT,
    "VICTORY_POINT": VP_CARD,
    "ROAD_BUILDING": ROAD_BUILDING,
    "YEAR_OF_PLENTY": PLENTY,
    "MONOPOLY": MONOPOLY,
}
COST = {
    "road": (1, 1, 0, 0, 0),
    "settlement": (1, 1, 1, 1, 0),
    "city": (0, 0, 0, 2, 3),
    "dev": (0, 0, 1, 1, 1),
}

# 相手の角の順（北・北東・南東・南・南西・北西）→ こちらの TOPO.hex_vertices の位置
# （こちらは角度 60k-30 度・画面の下向きが正なので k=0 北東 … k=5 北）
CORNER_ORDER = (5, 0, 1, 2, 3, 4)

# 立方体座標の向き（陸を向く向き）
DIRECTIONS = {
    "EAST": (1, -1, 0),
    "WEST": (-1, 1, 0),
    "NORTHEAST": (1, 0, -1),
    "NORTHWEST": (0, 1, -1),
    "SOUTHEAST": (0, -1, 1),
    "SOUTHWEST": (-1, 0, 1),
}
# BASE の盤の港の場所と向き（港の種類は局ごとに混ぜるが、場所と向きは決まっている）。
# 角の港は陸に1枚だけ接するので向きは1つに決まる。辺の港は記録した局の港の交換と合うことを確かめた。
BASE_PORT_DIRECTIONS = {
    (3, -3, 0): "WEST",
    (1, -3, 2): "NORTHWEST",
    (-1, -2, 3): "NORTHWEST",
    (-3, 0, 3): "NORTHEAST",
    (-3, 2, 1): "EAST",
    (-2, 3, -1): "EAST",
    (0, 3, -3): "SOUTHEAST",
    (2, 1, -3): "SOUTHWEST",
    (3, -1, -2): "SOUTHWEST",
}

_HEX_INDEX = {c: i for i, c in enumerate(HEX_COORDS)}
_EDGE_INDEX = {e: i for i, e in enumerate(TOPO.edges)}


def _hex_center(q: int, r: int) -> tuple[float, float]:
    return (math.sqrt(3) * (q + r / 2), 1.5 * r)


class BoardMap:
    """1局の盤（before / decide の state["map"]）とこちらの盤の対応。"""

    def __init__(self, map_json: dict[str, Any]):
        tiles = map_json["tiles"]
        land = sorted((t for t in tiles if t["type"] == "LAND"), key=lambda t: t["id"])
        self.hex_of_coord: dict[tuple[int, int, int], int] = {}
        self.coord_of_hex: dict[int, list[int]] = {}
        terrain = [DESERT] * len(HEX_COORDS)
        number = [0] * len(HEX_COORDS)
        self.vertex_of_node: list[int] = []
        node_of_vertex: dict[int, int] = {}
        for t in land:
            x, y, z = t["coordinate"]
            h = _HEX_INDEX[(x, z)]
            self.hex_of_coord[(x, y, z)] = h
            self.coord_of_hex[h] = [x, y, z]
            res = t.get("resource")
            terrain[h] = RES_IN[res] if res else DESERT
            number[h] = int(t.get("number") or 0)
            for k in CORNER_ORDER:
                v = TOPO.hex_vertices[h][k]
                if v not in node_of_vertex:
                    node_of_vertex[v] = len(self.vertex_of_node)
                    self.vertex_of_node.append(v)
        self.node_of_vertex = node_of_vertex
        if len(self.hex_of_coord) != len(HEX_COORDS):
            raise ValueError(f"land tiles {len(self.hex_of_coord)} != {len(HEX_COORDS)}")
        desert = terrain.index(DESERT)
        self.port_edges: list[int] = []
        port_kinds: list[int] = []
        for t in tiles:
            if t["type"] != "PORT":
                continue
            coord = tuple(t["coordinate"])
            d = t.get("direction") or BASE_PORT_DIRECTIONS[coord]
            dx, dy, dz = DIRECTIONS[d]
            land_h = _HEX_INDEX[(coord[0] + dx, coord[2] + dz)]
            px, py = _hex_center(coord[0], coord[2])
            near = sorted(
                TOPO.hex_vertices[land_h],
                key=lambda v: (TOPO.vertex_xy[v][0] - px) ** 2 + (TOPO.vertex_xy[v][1] - py) ** 2,
            )[:2]
            self.port_edges.append(_EDGE_INDEX[(min(near), max(near))])
            res = t.get("resource")
            port_kinds.append(RES_IN[res] if res else GENERIC)
        self.layout = Layout(
            terrain=tuple(terrain),
            number=tuple(number),
            ports=tuple(port_kinds),
            desert=desert,
        )
        self.vertex_port: dict[int, int] = {}
        for e, kind in zip(self.port_edges, port_kinds, strict=True):
            for v in TOPO.edges[e]:
                self.vertex_port[v] = kind

    # ---- 番号の行き来 ----
    def vertex(self, node: int) -> int:
        return self.vertex_of_node[node]

    def node(self, v: int) -> int:
        return self.node_of_vertex[v]

    def edge(self, nodes: list[int]) -> int:
        a, b = self.vertex(nodes[0]), self.vertex(nodes[1])
        return _EDGE_INDEX[(min(a, b), max(a, b))]

    def edge_nodes(self, e: int) -> list[int]:
        a, b = TOPO.edges[e]
        return sorted((self.node(a), self.node(b)))

    def hex(self, coord: list[int]) -> int:
        return self.hex_of_coord[tuple(coord)]


# ---- 手札の推定 ----


def _clip(hand: list[float]) -> list[float]:
    return [max(0.0, x) for x in hand]


def _settle(hand: list[float]) -> None:
    """払った分で資源が負になったら、その不足は盗んだ札の中身だったと分かるので、
    ほかの資源の見込みから同じ量を割合で移す（合計は変えない）。"""
    short = -sum(x for x in hand if x < 0)
    if short <= 1e-9:
        return
    pos = [r for r in range(5) if hand[r] > 0]
    have = sum(hand[r] for r in pos)
    take = min(short, have)
    for r in range(5):
        if hand[r] < 0:
            hand[r] = 0.0
    for r in pos:
        hand[r] -= take * hand[r] / have


def track_hands(
    bm: BoardMap, state: dict[str, Any], n_initial: int | None = None
) -> tuple[list[list[float]], list[int]]:
    """action_records を頭から数え直し、各席の資源の見込み（小数）と銀行の残りを返す。

    見えない札（ほかの人どうしの盗み）は、盗まれた人の手札の割合で分けた期待値で持つ。
    産出で銀行が足りないときは比較相手と同じく、その資源は誰にも渡さない（R-004 の違いの表）。
    """
    colors = state["colors"]
    n = len(colors)
    idx = {c: i for i, c in enumerate(colors)}
    hands = [[0.0] * 5 for _ in range(n)]
    bank = [19] * 5
    owner: dict[int, int] = {}
    city: set[int] = set()
    robber = bm.layout.desert
    initial_settles = [0] * n
    free_roads = [0] * n
    n_initial = 4 * n if n_initial is None else n_initial  # 初期配置は開拓地と道を2回ずつ

    def gain(p: int, r: int, k: float = 1.0) -> None:
        hands[p][r] += k
        bank[r] -= round(k)

    def pay(p: int, cost: tuple[int, ...]) -> None:
        for r, c in enumerate(cost):
            if c:
                hands[p][r] -= c
                bank[r] += c
        _settle(hands[p])

    for i, (action, result) in enumerate(state.get("action_records") or []):
        color, kind, val = action
        p = idx[color]
        initial = i < n_initial
        if kind == "BUILD_SETTLEMENT":
            v = bm.vertex(val)
            owner[v] = p
            if initial:
                initial_settles[p] += 1
                if initial_settles[p] == 2:
                    for h in TOPO.vertex_hexes[v]:
                        if bm.layout.terrain[h] != DESERT:
                            gain(p, bm.layout.terrain[h])
            else:
                pay(p, COST["settlement"])
        elif kind == "BUILD_ROAD":
            if initial:
                pass
            elif free_roads[p] > 0:
                free_roads[p] -= 1
            else:
                pay(p, COST["road"])
        elif kind == "BUILD_CITY":
            city.add(bm.vertex(val))
            pay(p, COST["city"])
        elif kind == "BUY_DEVELOPMENT_CARD":
            pay(p, COST["dev"])
        elif kind == "PLAY_ROAD_BUILDING":
            free_roads[p] = 2
        elif kind == "END_TURN":
            free_roads[p] = 0
        elif kind == "ROLL":
            dice = val if isinstance(val, list) else result
            if not isinstance(dice, list):
                continue
            d = sum(dice)
            if d == 7:
                continue
            want = [[0] * 5 for _ in range(n)]
            for h, num in enumerate(bm.layout.number):
                if num != d or h == robber:
                    continue
                r = bm.layout.terrain[h]
                for v in TOPO.hex_vertices[h]:
                    q = owner.get(v)
                    if q is not None:
                        want[q][r] += 2 if v in city else 1
            for r in range(5):
                total = sum(want[q][r] for q in range(n))
                if total and total <= bank[r]:
                    for q in range(n):
                        if want[q][r]:
                            gain(q, r, want[q][r])
        elif kind == "DISCARD_RESOURCE":
            cards = val if isinstance(val, list) else [val if val is not None else result]
            for c in cards:
                if c in RES_IN:
                    r = RES_IN[c]
                    hands[p][r] -= 1
                    bank[r] += 1
            _settle(hands[p])
        elif kind == "MOVE_ROBBER":
            robber = bm.hex(val[0])
            victim = val[1] if len(val) > 1 else None
            if victim is None:
                continue
            q = idx[victim]
            if isinstance(result, str) and result in RES_IN:
                r = RES_IN[result]
                hands[q][r] -= 1
                hands[p][r] += 1
            else:
                vh = _clip(hands[q])
                s = sum(vh)
                if s <= 0:
                    continue
                for r in range(5):
                    share = vh[r] / s
                    hands[q][r] -= share
                    hands[p][r] += share
        elif kind == "MARITIME_TRADE":
            give = [c for c in val[:-1] if c is not None]
            for c in give:
                hands[p][RES_IN[c]] -= 1
                bank[RES_IN[c]] += 1
            _settle(hands[p])
            gain(p, RES_IN[val[-1]])
        elif kind == "PLAY_YEAR_OF_PLENTY":
            for c in val or []:
                gain(p, RES_IN[c])
        elif kind == "PLAY_MONOPOLY":
            r = RES_IN[val]
            for q in range(n):
                if q != p:
                    k = max(0.0, hands[q][r])
                    hands[q][r] -= k
                    hands[p][r] += k
    return hands, bank


def round_hand(est: list[float], total: int) -> list[int]:
    """小数の見込みを、合計が total になる整数に丸める（大きい端数から1枚ずつ）。"""
    est = _clip(est)
    s = sum(est)
    if total <= 0:
        return [0] * 5
    if s <= 0:
        est, s = [1.0] * 5, 5.0
    scaled = [x * total / s for x in est]
    out = [int(math.floor(x)) for x in scaled]
    rest = total - sum(out)
    order = sorted(range(5), key=lambda r: (out[r] - scaled[r], r))
    for r in order[:rest]:
        out[r] += 1
    return out


def estimate_hands(bm: BoardMap, state: dict[str, Any], me: int) -> list[list[int]]:
    """各席の資源（整数）。自分は見えている内訳、ほかの人は数え直した見込みを見えている枚数に合わせる。"""
    ps = state["player_state"]
    est, _bank = track_hands(bm, state)
    out = []
    for i in range(len(state["colors"])):
        if f"P{i}_WOOD_IN_HAND" in ps:
            out.append([int(ps[f"P{i}_{k}_IN_HAND"]) for k in RES_KEYS])
        else:
            total = int(ps.get(f"P{i}_NUM_RESOURCES_IN_HAND", round(sum(_clip(est[i])))))
            out.append(round_hand(est[i], total))
    return out


# ---- 局面の写し ----


def _phase(state: dict[str, Any], ps: dict[str, Any], cur: int) -> int:
    prompt = state.get("current_prompt")
    if prompt == "BUILD_INITIAL_SETTLEMENT":
        return SETUP_SETTLE
    if prompt == "BUILD_INITIAL_ROAD":
        return SETUP_ROAD
    if prompt == "DISCARD" or state.get("is_discarding"):
        return DISCARD
    if prompt == "MOVE_ROBBER":
        return ROBBER
    if state.get("is_road_building"):
        return FREE_ROAD
    return MAIN if ps.get(f"P{cur}_HAS_ROLLED") else PRE_ROLL


def to_game(bm: BoardMap, state: dict[str, Any], me: int, seed: int | None = None) -> Game:
    """decide の state から、こちらの Game を作る（ほかの人の手札・発展カードは推した値）。"""
    rng = random.Random(seed)
    colors = state["colors"]
    n = len(colors)
    ps = state["player_state"]
    g = Game(n_players=n, seed=rng.getrandbits(64), layout=bm.layout)
    g.vertex_port = dict(bm.vertex_port)
    board = state["board"]
    idx = {c: i for i, c in enumerate(colors)}
    for node, color, kind in board.get("buildings") or []:
        v = bm.vertex(node)
        g.building[v] = idx[color]
        g.is_city[v] = kind == "CITY"
    for nodes, color in board.get("roads") or []:
        g.road[bm.edge(nodes)] = idx[color]
    g.robber = bm.hex(board["robber_coordinate"])
    hands = estimate_hands(bm, state, me)
    deck_left = state.get("development_listdeck") or {}
    unseen = {DEV_IN[k]: 0 for k in DEV_IN}  # 自分に見えない、まだ使われていない札（山を除く）
    for card in DEV_DECK:
        unseen[card] += 1
    for k, c in deck_left.items():
        unseen[DEV_IN[k]] -= int(c)
    for i in range(n):
        for k, c in DEV_IN.items():
            unseen[c] -= int(ps.get(f"P{i}_PLAYED_{k}", 0))
            if i == me:
                unseen[c] -= int(ps.get(f"P{i}_{k}_IN_HAND", 0))
    for i, pl in enumerate(g.players):
        pl.hand = hands[i]
        pl.roads = MAX_ROADS - int(ps.get(f"P{i}_ROADS_AVAILABLE", MAX_ROADS))
        pl.settlements = MAX_SETTLEMENTS - int(
            ps.get(f"P{i}_SETTLEMENTS_AVAILABLE", MAX_SETTLEMENTS)
        )
        pl.cities = MAX_CITIES - int(ps.get(f"P{i}_CITIES_AVAILABLE", MAX_CITIES))
        pl.knights = int(ps.get(f"P{i}_PLAYED_KNIGHT", 0))
        pl.dev = [0] * 5
        pl.dev_new = [0] * 5
        if i == me:
            for k, c in DEV_IN.items():
                have = int(ps.get(f"P{i}_{k}_IN_HAND", 0))
                pl.dev[c] = have
                if k != "VICTORY_POINT" and have and not ps.get(f"P{i}_{k}_OWNED_AT_START", True):
                    pl.dev_new[c] = have  # この手番に買った札（まだ使えない）
        else:
            k_cards = int(ps.get(f"P{i}_NUM_DEVELOPMENT_CARDS_IN_HAND", 0))
            total_unseen = sum(max(0, x) for x in unseen.values())
            if k_cards and total_unseen:
                est = [0.0] * 5
                for c, x in unseen.items():
                    est[c] = max(0, x) * k_cards / total_unseen
                pl.dev = round_hand(est, k_cards)
        if ps.get(f"P{i}_HAS_ROAD"):
            g.longest_holder = i
        if ps.get(f"P{i}_HAS_ARMY"):
            g.army_holder = i
    deck = [DEV_IN[k] for k, c in deck_left.items() for _ in range(int(c))]
    rng.shuffle(deck)
    g.dev_deck = deck
    g.bank = [int(x) for x in state.get("resource_freqdeck") or [19] * 5]
    g.longest_len = [g.road_length(q) for q in range(n)]
    g.longest_fresh = True
    g.turns = int(state.get("num_turns", 0))
    cur = int(state.get("current_turn_index", state.get("current_player_index", 0)))
    g.current = cur
    g.rolled = bool(ps.get(f"P{cur}_HAS_ROLLED"))
    g.dev_played = bool(ps.get(f"P{cur}_HAS_PLAYED_DEVELOPMENT_CARD_IN_TURN"))
    g.phase = _phase(state, ps, cur)
    records = state.get("action_records") or []
    if g.phase in (SETUP_SETTLE, SETUP_ROAD):
        g.setup_step = sum(1 for a, _ in records[: 4 * n] if a[1] == "BUILD_ROAD")
        g.current = g.setup_order[min(g.setup_step, len(g.setup_order) - 1)]
        if g.phase == SETUP_ROAD:
            last = [a for a, _ in records if a[1] == "BUILD_SETTLEMENT"]
            g.last_settlement = bm.vertex(last[-1][2])
    elif g.phase == DISCARD:
        counts = state.get("discard_counts") or [0] * n
        acting = int(state.get("current_player_index", me))
        queue = [(acting, int(counts[acting]) or 1)]
        for k in range(n):
            q = (cur + k) % n
            if q != acting and int(counts[q]) > 0:
                queue.append((q, int(counts[q])))
        g.discard_queue = queue
    elif g.phase == FREE_ROAD:
        g.free_roads = max(1, int(state.get("free_roads_available", 1)))
    return g


# ---- 手の写し ----


def to_ours(bm: BoardMap, state: dict[str, Any], action: list[Any]) -> tuple | None:
    """相手の手 [色, 種類, 値] をこちらの手にする。こちらに無い手は None。"""
    _color, kind, val = action
    prompt = state.get("current_prompt")
    if kind == "BUILD_SETTLEMENT":
        v = bm.vertex(val)
        return ("settle", v) if prompt == "BUILD_INITIAL_SETTLEMENT" else ("build_settlement", v)
    if kind == "BUILD_ROAD":
        e = bm.edge(val)
        if prompt == "BUILD_INITIAL_ROAD":
            return ("road", e)
        if state.get("is_road_building"):
            return ("free_road", e)
        return ("build_road", e)
    if kind == "BUILD_CITY":
        return ("build_city", bm.vertex(val))
    if kind == "ROLL":
        return ("roll",)
    if kind == "END_TURN":
        return ("end",)
    if kind == "BUY_DEVELOPMENT_CARD":
        return ("buy_dev",)
    if kind == "PLAY_KNIGHT_CARD":
        return ("knight",)
    if kind == "PLAY_ROAD_BUILDING":
        return ("road_building",)
    if kind == "PLAY_YEAR_OF_PLENTY":
        if isinstance(val, list) and len(val) == 2:
            a, b = sorted(RES_IN[c] for c in val)
            return ("plenty", a, b)
        return None  # 1枚だけ取る手はこちらに無い
    if kind == "PLAY_MONOPOLY":
        return ("monopoly", RES_IN[val])
    if kind == "MARITIME_TRADE":
        return ("trade", RES_IN[val[0]], RES_IN[val[-1]])
    if kind == "DISCARD_RESOURCE":
        return ("discard", RES_IN[val]) if isinstance(val, str) else None
    if kind == "MOVE_ROBBER":
        return ("robber", bm.hex(val[0]))
    return None


def choose(
    bm: BoardMap,
    state: dict[str, Any],
    playable: list[list[Any]],
    agent: Any,
    my_color: str,
    seed: int | None = None,
) -> tuple[list[Any], bool]:
    """こちらの AI に手を選ばせ、相手の打てる手の1つで返す。

    2つめは「写せずに代わりの手にした」か。
    """
    if len(playable) == 1:
        return playable[0], False
    colors = state["colors"]
    me = colors.index(my_color)
    g = to_game(bm, state, me, seed)
    by_ours: dict[tuple, list[list[Any]]] = {}
    for a in playable:
        o = to_ours(bm, state, a)
        if o is not None:
            by_ours.setdefault(o, []).append(a)
    a = agent.act(g)
    fallback = a not in by_ours
    if fallback:
        legal = set(g.legal_actions())
        common = [o for o in by_ours if o in legal]
        if common and hasattr(agent, "_best"):
            a = agent._best(g, g.to_act, common)
        elif by_ours:
            a = next(iter(by_ours))
        else:
            return playable[0], True
    cands = by_ours[a]
    if a[0] == "robber" and len(cands) > 1:
        c = g.clone(rng=random.Random(seed).getrandbits(64))
        c.apply(a)
        if c.phase == STEAL:
            s = agent.act(c)
            victim = colors[s[1]] if s[0] == "steal" else None
            for x in cands:
                if x[2][1] == victim:
                    return x, fallback
    return cands[0], fallback
