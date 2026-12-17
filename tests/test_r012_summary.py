"""R-012 のまとめ（scripts/r012_summary.py）が、橋渡しの行と局の記録を正しく数える。"""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("r012_summary", ROOT / "scripts" / "r012_summary.py")
r012 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(r012)


def test_isle_counts_wins_seats_and_stats_across_processes(tmp_path):
    d = tmp_path / "r-012-isle-0"
    d.mkdir()
    lines = [
        "[isle-bridge] game seat=0 color=RED winner=RED",
        "[isle-bridge] games=1 decides=10 avg_ms=2.0 max_ms=5.0 fallbacks=0 errors=0 wins={}",
        "[isle-bridge] game seat=2 color=RED winner=BLUE",
        "[isle-bridge] games=2 decides=30 avg_ms=3.0 max_ms=9.0 fallbacks=1 errors=0 wins={}",
        # 新しいプロセス（games が戻る）
        "[isle-bridge] game seat=2 color=RED winner=None",
        "[isle-bridge] games=1 decides=10 avg_ms=1.0 max_ms=4.0 fallbacks=0 errors=1 wins={}",
    ]
    (d / "play.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    r = r012.read_isle((d / "play.txt").read_text(encoding="utf-8"))
    assert (r["games"], r["wins"], r["no_winner"]) == (3, 1, 1)
    assert r["seat_n"] == [1, 0, 2, 0] and r["seat_w"] == [1, 0, 0, 0]
    assert (r["fallbacks"], r["errors"], r["decides"]) == (1, 1, 40)
    assert abs(r["ms"] - (90 + 10)) < 1e-9 and r["max_ms"] == 9.0
    out = r012.summarize([str(d)])
    assert "1/3 = 33.3%" in out


def test_ab4_counts_winner_seat_from_game_records(tmp_path):
    d = tmp_path / "r-012-ab4-0" / "games"
    d.mkdir(parents=True)
    for i, vps in enumerate([[3, 10, 4, 5], [10, 2, 2, 2], [9, 9, 9, 9]]):
        g = {
            "game": {"vps_to_win": 10},
            "colors": ["RED", "BLUE", "WHITE", "ORANGE"],
            "player_state": {f"P{j}_ACTUAL_VICTORY_POINTS": v for j, v in enumerate(vps)},
        }
        (d / f"g{i}.json").write_text(json.dumps(g), encoding="utf-8")
    out = r012.summarize([str(d.parent)])
    assert "ab4: 3局  勝者なし 1" in out
    assert "座った順 1: 1/3" in out and "座った順 2: 1/3" in out


def test_interval_matches_experiments_style():
    assert r012.interval(144, 400) == "144/400 = 36.0%（95%の幅 31.3〜40.7%）"
