"""橋渡し（src/isle/bridge.py）が比較相手の exec ボットの決まりどおりに答えるか（R-015）。

比較相手は動かさず、決まり（docs/EXPERIMENTS.md 2026-11-20 R-004）の形の手紙を作って確かめる。
"""

import gzip
import io
import json
import subprocess
import sys
from pathlib import Path

from isle import bridge

ROOT = Path(__file__).resolve().parents[1]

ACTIONS = [
    ["BLUE", "ROLL", None],
    ["BLUE", "BUILD_ROAD", [3, 4]],
    ["BLUE", "END_TURN", None],
]


def _lines(*msgs):
    return "".join(json.dumps(m) + "\n" for m in msgs)


def _game(color="BLUE", winner="BLUE", actions=ACTIONS):
    return [
        {
            "type": "before",
            "protocol_version": 1,
            "game_id": "g",
            "color": color,
            "state": {"map": {"tiles": []}},
        },
        {
            "type": "decide",
            "game_id": "g",
            "color": color,
            "state": {},
            "playable_actions": actions,
        },
        {"type": "step", "game_id": "g", "action": ["RED", "END_TURN", None]},
        {"type": "after", "game_id": "g", "winning_color": winner},
    ]


def test_handshake_and_decide_answer_only_where_expected():
    out = io.StringIO()
    stats = bridge.run(
        io.StringIO(_lines({"type": "hello", "protocol_version": 1}, *_game())), out, seed=0
    )
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    # 答えるのは hello と decide の2つだけ
    assert len(replies) == 2
    assert replies[0]["protocol_version"] == 1 and replies[0]["observe"] is True
    assert replies[1]["action"] in ACTIONS  # 一覧の手をそのまま返す
    assert stats.games == 1 and stats.decides == 1 and stats.wins == {"me": 1}


def test_prefers_city_then_settlement():
    acts = [["RED", "END_TURN", None], ["RED", "BUILD_SETTLEMENT", 5], ["RED", "BUILD_CITY", 7]]
    rng = bridge.random.Random(0)
    assert bridge.pick_action({}, acts, rng) == ["RED", "BUILD_CITY", 7]
    assert bridge.pick_action({}, acts[:2], rng) == ["RED", "BUILD_SETTLEMENT", 5]


def test_bad_lines_and_unknown_types_do_not_crash():
    text = "not json\n\n[1,2]\n" + _lines({"type": "future_kind"}, *_game())
    out = io.StringIO()
    bridge.run(io.StringIO(text), out, seed=0)
    assert len(out.getvalue().splitlines()) == 1  # decide だけに答える


def test_recorder_keeps_first_games_and_appends(tmp_path):
    log = tmp_path / "m.jsonl.gz"
    msgs = [{"type": "hello", "protocol_version": 1}, *_game(), *_game(), *_game()]
    bridge.run(io.StringIO(_lines(*msgs)), io.StringIO(), log_path=str(log), record_games=2)
    # 局ごとにプロセスが起こし直されても前の記録が消えない
    bridge.run(
        io.StringIO(_lines({"type": "hello", "protocol_version": 1}, *_game())),
        io.StringIO(),
        log_path=str(log),
        record_games=2,
    )
    rows = [json.loads(x) for x in gzip.open(log, "rt", encoding="utf-8")]
    befores = [r for r in rows if r["msg"]["type"] == "before"]
    assert len(befores) == 3  # 1回目は2局まで、2回目は1局
    decides = [r for r in rows if r["msg"]["type"] == "decide"]
    assert all(r["reply"]["action"] in ACTIONS for r in decides)


def test_runs_as_a_separate_program():
    msgs = _lines({"type": "hello", "protocol_version": 1}, *_game())
    p = subprocess.run(
        [sys.executable, "-m", "isle.bridge"],
        input=msgs,
        capture_output=True,
        text=True,
        cwd=ROOT,
        env={"PYTHONPATH": str(ROOT / "src"), "ISLE_BRIDGE_SEED": "1"},
        timeout=60,
    )
    assert p.returncode == 0, p.stderr
    replies = [json.loads(x) for x in p.stdout.splitlines()]
    assert replies[0]["name"] == bridge.NAME and replies[1]["action"] in ACTIONS
    assert "games=1" in p.stderr


def test_bridge_does_not_import_the_opponent():
    src = (ROOT / "src" / "isle" / "bridge.py").read_text(encoding="utf-8")
    assert "import catanatron" not in src and "from catanatron" not in src
