"""比較相手の盤・局面・手をこちらに写す表（src/isle/bridge_map.py、R-010）。

R-015 で記録した JSON（research-results の runs/r015-20261202/）から切り出した例で確かめる:
- tests/data/bridge/r015_games.json.gz: 終局した4局の全部の情報（全員の手札・盗んだ札が見える）
- tests/data/bridge/r015_decides.jsonl.gz: 橋渡しに届いた before と decide 135回（見える分だけ）
比較相手のコードは読み込まない。
"""

import gzip
import json
from pathlib import Path

import pytest

from isle import bridge
from isle.agents import make_agent
from isle.board import TOPO
from isle.bridge_map import (
    RES_KEYS,
    BoardMap,
    choose,
    round_hand,
    to_game,
    to_ours,
    track_hands,
)
from isle.game import PRE_ROLL

DATA = Path(__file__).resolve().parent / "data" / "bridge"


def _games():
    with gzip.open(DATA / "r015_games.json.gz", "rt", encoding="utf-8") as f:
        return json.load(f)


def _decides():
    """(盤, decide の手紙) を順に返す。"""
    bm = None
    out = []
    with gzip.open(DATA / "r015_decides.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            m = json.loads(line)
            if m["type"] == "before":
                bm = BoardMap(m["state"]["map"])
            else:
                out.append((bm, m))
    return out


def test_board_map_is_one_to_one_and_ports_on_coast():
    bm = BoardMap(_games()[0]["map"])
    assert sorted(bm.vertex_of_node) == list(range(54))
    assert len(set(bm.port_edges)) == 9
    assert all(e in TOPO.coastal_edges for e in bm.port_edges)
    # 港どうしは頂点を共有しない
    vs = [v for e in bm.port_edges for v in TOPO.edges[e]]
    assert len(vs) == len(set(vs)) == 18


@pytest.mark.parametrize("i", range(4))
def test_full_replay_matches_final_hands_and_bank(i):
    """全部見える記録を頭から数え直すと、終局の全員の手札と銀行の残りに一致する
    （頂点の番号・道・産出・港の交換の写しがすべて合っている）。"""
    s = _games()[i]
    bm = BoardMap(s["map"])
    for (_c, kind, val), _res in s["action_records"]:
        if kind == "BUILD_ROAD":
            bm.edge(val)  # 道は必ずこちらの辺になる（なければ KeyError）
    hands, bank = track_hands(bm, s)
    ps = s["player_state"]
    for p in range(4):
        assert [round(x, 6) for x in hands[p]] == [ps[f"P{p}_{k}_IN_HAND"] for k in RES_KEYS]
    assert bank == s["resource_freqdeck"]


def test_hidden_steals_estimate_is_close():
    """盗んだ札が見えない（自分以外）ときの推定。全部見える数え直しとの差（L1）の平均が1枚未満。"""
    total = count = exact = 0
    for s in _games():
        bm = BoardMap(s["map"])
        recs = s["action_records"]
        for me, color in enumerate(s["colors"]):
            masked = [
                [a, res if a[1] != "MOVE_ROBBER" or a[0] == color else None] for a, res in recs
            ]
            for k in range(20, len(recs), 10):
                truth, _ = track_hands(bm, {**s, "action_records": recs[:k]})
                est, _ = track_hands(bm, {**s, "action_records": masked[:k]})
                for q in range(4):
                    if q == me:
                        continue
                    t = [round(x) for x in truth[q]]
                    e = round_hand(est[q], sum(t))
                    d = sum(abs(a - b) for a, b in zip(t, e, strict=True))
                    total += d
                    count += 1
                    exact += d == 0
    assert count == 1464
    assert total / count < 1.0
    assert exact / count > 0.6


def test_round_hand_keeps_total():
    assert round_hand([0.4, 0.4, 0.2, 0, 0], 1) == [1, 0, 0, 0, 0]
    assert sum(round_hand([1.2, -0.5, 3.3, 0, 0.1], 4)) == 4
    assert round_hand([0, 0, 0, 0, 0], 2) == [1, 1, 0, 0, 0]
    assert round_hand([1, 1, 1, 1, 1], 0) == [0] * 5


def test_decide_states_match_our_legal_actions():
    """decide の打てる手を写した集合と、写した局面でのこちらの打てる手が同じ。
    違ってよいのは、サイコロの前の道づくりカード
    （こちらはサイコロの前は騎士だけ、R-004 の違いの表）。"""
    rows = _decides()
    assert len(rows) == 135
    prompts = set()
    for bm, m in rows:
        s = m["state"]
        prompts.add(s["current_prompt"])
        me = s["colors"].index(m["color"])
        g = to_game(bm, s, me, seed=0)
        assert g.to_act == me
        assert sum(g.players[me].hand) == sum(
            s["player_state"][f"P{me}_{k}_IN_HAND"] for k in RES_KEYS
        )
        theirs = {to_ours(bm, s, a) for a in m["playable_actions"]} - {None}
        ours = set(g.legal_actions())
        diff = theirs ^ ours
        assert all(a == ("road_building",) and g.phase == PRE_ROLL for a in diff), (
            s["current_prompt"],
            diff,
        )
    assert prompts == {
        "BUILD_INITIAL_SETTLEMENT",
        "BUILD_INITIAL_ROAD",
        "PLAY_TURN",
        "DISCARD",
        "MOVE_ROBBER",
    }


def test_choose_returns_playable_action_from_our_ai():
    agent = make_agent("greedy_win", seed=0)
    fallbacks = 0
    robbers = 0
    for bm, m in _decides():
        action, fell_back = choose(bm, m["state"], m["playable_actions"], agent, m["color"], seed=1)
        assert action in m["playable_actions"]
        fallbacks += fell_back
        if action[1] == "MOVE_ROBBER":
            robbers += 1
            # 奪える相手がいる場所なら、こちらの AI が選んだ相手（None でない）
            others = [a for a in m["playable_actions"] if a[2][0] == action[2][0]]
            assert action[2][1] is not None or all(a[2][1] is None for a in others)
    assert fallbacks == 0
    assert robbers > 0


def test_bridge_answers_with_our_ai_over_recorded_messages():
    """記録した手紙を橋渡しに流すと、全部の decide に打てる手で答え、写し損ね・例外が0。"""
    msgs = []
    with gzip.open(DATA / "r015_decides.jsonl.gz", "rt", encoding="utf-8") as f:
        msgs = [json.loads(x) for x in f]
    import io

    out = io.StringIO()
    stats = bridge.run(io.StringIO("".join(json.dumps(m) + "\n" for m in msgs)), out, seed=0)
    replies = [json.loads(x)["action"] for x in out.getvalue().splitlines()]
    decides = [m for m in msgs if m["type"] == "decide"]
    assert len(replies) == len(decides)
    assert all(r in m["playable_actions"] for r, m in zip(replies, decides, strict=True))
    assert stats.errors == 0 and stats.fallbacks == 0


def test_choose_works_with_mcts_agent():
    """R-012: 一番強い AI（MCTS）も、写した局面で打てる手を選べる（写し損ね0）。"""
    agent = make_agent("mcts", seed=0)
    fallbacks = 0
    for bm, m in _decides()[:40]:
        action, fell_back = choose(bm, m["state"], m["playable_actions"], agent, m["color"], seed=1)
        assert action in m["playable_actions"]
        fallbacks += fell_back
    assert fallbacks == 0
    assert agent.searches > 0
