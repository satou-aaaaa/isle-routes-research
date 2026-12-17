"""R-012 の結果をまとめる（scripts/bridge_r012.sh が書いたフォルダを読む）。

使い方: python scripts/r012_summary.py <フォルダ>...
（research-results の runs/r012-...-<番号>/ を並べる）

- こちらの AI の局（play.txt に橋渡しの
  `[isle-bridge] game seat=.. color=.. winner=..` の行がある）:
  勝ち・勝率（95%の幅）・座った順ごとの勝ち、置き換え（fallbacks）・落ちた回数（errors）・1手の時間。
- AlphaBeta 4人の局（games/*.json だけ）: 座った順ごとの勝ちの割合。
95%の幅は正規近似（EXPERIMENTS のほかの表と同じ）。
比較相手のコードは読み込まない（JSON を読むだけ）。
"""

from __future__ import annotations

import glob
import json
import math
import re
import sys
from pathlib import Path

GAME = re.compile(r"\[isle-bridge\] game seat=(\S+) color=(\S+) winner=(\S+)")
STAT = re.compile(
    r"\[isle-bridge\] games=(\d+) decides=(\d+) avg_ms=([\d.]+) max_ms=([\d.]+) "
    r"fallbacks=(\d+) errors=(\d+)"
)


def interval(k: int, n: int) -> str:
    if n == 0:
        return "0局"
    p = k / n
    h = 1.96 * math.sqrt(p * (1 - p) / n)
    return f"{k}/{n} = {100 * p:.1f}%（95%の幅 {100 * (p - h):.1f}〜{100 * (p + h):.1f}%）"


def winner_seat(game: dict) -> int | None:
    ps = game.get("player_state") or {}
    need = (game.get("game") or {}).get("vps_to_win", 10)
    for i in range(len(game.get("colors") or [])):
        if ps.get(f"P{i}_ACTUAL_VICTORY_POINTS", 0) >= need:
            return i
    return None  # 手番の上限で終わった局


def read_isle(text: str) -> dict:
    games = wins = 0
    seat_n = [0, 0, 0, 0]
    seat_w = [0, 0, 0, 0]
    no_winner = 0
    for seat, color, winner in GAME.findall(text):
        games += 1
        won = winner == color
        wins += won
        no_winner += winner == "None"
        if seat.isdigit() and int(seat) < 4:
            seat_n[int(seat)] += 1
            seat_w[int(seat)] += won
    # 橋渡しの数えは1つのプロセスの中で増えていく。新しいプロセスで games が戻ったら足し直す
    fb = er = decides = 0
    ms = 0.0
    max_ms = 0.0
    prev = None
    for m in STAT.finditer(text):
        g, d, avg, mx, f, e = int(m[1]), int(m[2]), float(m[3]), float(m[4]), int(m[5]), int(m[6])
        if prev is not None and g > prev[0]:
            fb += f - prev[1]
            er += e - prev[2]
            ms += avg * d - prev[3] * prev[4]
            decides += d - prev[4]
        else:
            fb += f
            er += e
            ms += avg * d
            decides += d
        max_ms = max(max_ms, mx)
        prev = (g, f, e, avg, d)
    return {
        "games": games,
        "wins": wins,
        "no_winner": no_winner,
        "seat_n": seat_n,
        "seat_w": seat_w,
        "fallbacks": fb,
        "errors": er,
        "decides": decides,
        "ms": ms,
        "max_ms": max_ms,
    }


def read_ab4(paths: list[str]) -> dict:
    seat_w = [0, 0, 0, 0]
    games = no_winner = 0
    for p in paths:
        with open(p, encoding="utf-8") as f:
            s = winner_seat(json.load(f))
        games += 1
        if s is None:
            no_winner += 1
        else:
            seat_w[s] += 1
    return {"games": games, "seat_w": seat_w, "no_winner": no_winner}


def summarize(dirs: list[str]) -> str:
    isle = None
    ab4 = {"games": 0, "seat_w": [0, 0, 0, 0], "no_winner": 0}
    for d in dirs:
        play = Path(d) / "play.txt"
        text = play.read_text(encoding="utf-8", errors="replace") if play.exists() else ""
        if GAME.search(text):
            r = read_isle(text)
            if isle is None:
                isle = r
            else:
                for k, v in r.items():
                    if isinstance(v, list):
                        isle[k] = [a + b for a, b in zip(isle[k], v, strict=True)]
                    elif k == "max_ms":
                        isle[k] = max(isle[k], v)
                    else:
                        isle[k] += v
        else:
            r = read_ab4(sorted(glob.glob(f"{d}/games/*.json")))
            ab4["games"] += r["games"]
            ab4["no_winner"] += r["no_winner"]
            ab4["seat_w"] = [a + b for a, b in zip(ab4["seat_w"], r["seat_w"], strict=True)]
    lines = []
    if isle is not None:
        won = interval(isle["wins"], isle["games"])
        lines.append(f"isle: 勝ち {won}  勝者なし {isle['no_winner']}")
        for i in range(4):
            lines.append(f"  座った順 {i + 1}: {interval(isle['seat_w'][i], isle['seat_n'][i])}")
        avg = isle["ms"] / isle["decides"] if isle["decides"] else 0.0
        lines.append(
            f"  fallbacks={isle['fallbacks']} errors={isle['errors']} decides={isle['decides']} "
            f"avg_ms={avg:.1f} max_ms={isle['max_ms']:.1f}"
        )
    if ab4["games"]:
        lines.append(f"ab4: {ab4['games']}局  勝者なし {ab4['no_winner']}")
        for i in range(4):
            lines.append(f"  座った順 {i + 1}: {interval(ab4['seat_w'][i], ab4['games'])}")
    return "\n".join(lines)


if __name__ == "__main__":
    print(summarize(sys.argv[1:]))
