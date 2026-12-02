"""比較相手（公開の強い AI、GPL）の対局に、別のプログラムとして加わる橋渡し（R-015 → R-010）。

比較相手が審判になり、このプログラムとは標準入出力で1行1つの JSON を送り合う
（exec ボットの決まり、protocol_version 1。設計は docs/EXPERIMENTS.md 2026-11-20 R-004）:

- hello（版の確かめ）→ {"protocol_version": 1, "name": ..., "observe": true} を返す
- before（盤全体。"map" はここにだけ入る）→ 返さない
- decide（state と playable_actions）→ {"action": [色, 手の種類, 値]} を返す
  （打てる手の一覧から1つをそのまま）
- step（ほかの人の手。observe が true のときだけ届く）→ 返さない
- after（winning_color）→ 返さない

比較相手のモジュールは import しない
（NOTICE.md「GPL のコードは取り込まず、比較相手として別に動かすだけ」）。

いまの段階（R-015）は「骨組み＋記録」: 届いた JSON をそのまま記録し（ISLE_BRIDGE_LOG）、
手は簡単な決まりで選ぶ。盤・局面・手をこちらのエンジンに写してこちらの AI に打たせるのは、
記録した例を元に R-010 で作る。

使い方（比較相手を入れた環境で。Actions の research-run.yml からだけ動かす）:
    bash scripts/bridge_record.sh 2
"""

from __future__ import annotations

import gzip
import json
import os
import random
import sys
import time
from typing import IO, Any

PROTOCOL_VERSION = 1
NAME = "isle-bridge"
BRIDGE_VERSION = "0.1"  # 記録の形を変えたら上げる

# 簡単な決まりで選ぶときの好み（先にあるほど選ぶ）。R-010 でこちらの AI に置き換える。
PREFERRED = ("BUILD_CITY", "BUILD_SETTLEMENT")


class Recorder:
    """届いた JSON を1行1つで書く（.gz で終わる名前なら gzip）。最初の max_games 局だけ書く。"""

    def __init__(self, path: str | None, max_games: int = 2):
        self.max_games = max_games
        self.games = 0
        self.f: IO[str] | None = None
        if path:
            d = os.path.dirname(path)
            if d:
                os.makedirs(d, exist_ok=True)
            # 比較相手が局ごとにプロセスを起こし直しても消えないように、足していく
            if path.endswith(".gz"):
                self.f = gzip.open(path, "at", encoding="utf-8")
            else:
                self.f = open(path, "a", encoding="utf-8")

    def write(self, msg: dict[str, Any], reply: Any = None) -> None:
        if self.f is None:
            return
        if msg.get("type") == "before":
            self.games += 1
        # hello と、記録する局の中の手紙だけ書く。after は数えた局のものなら書く
        if msg.get("type") != "hello" and self.games > self.max_games:
            return
        row: dict[str, Any] = {"pid": os.getpid(), "msg": msg}
        if reply is not None:
            row["reply"] = reply
        self.f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        self.f.flush()

    def close(self) -> None:
        if self.f is not None:
            self.f.close()
            self.f = None


def pick_action(state: dict[str, Any], actions: list[list[Any]], rng: random.Random) -> list[Any]:
    """打てる手の一覧から1つを選んで、そのまま返す（骨組みの段階の簡単な決まり）。"""
    for kind in PREFERRED:
        for a in actions:
            if isinstance(a, list) and len(a) == 3 and a[1] == kind:
                return a
    return rng.choice(actions)


class Stats:
    """1つのプロセスの間の数え（局数・手を決めた回数・いちばん長くかかった時間）。"""

    def __init__(self) -> None:
        self.games = 0
        self.decides = 0
        self.max_ms = 0.0
        self.total_ms = 0.0
        self.wins: dict[str, int] = {}
        self.my_color: str | None = None

    def line(self) -> str:
        avg = self.total_ms / self.decides if self.decides else 0.0
        return (
            f"[{NAME}] games={self.games} decides={self.decides} "
            f"avg_ms={avg:.1f} max_ms={self.max_ms:.1f} wins={json.dumps(self.wins)}"
        )


def handle(msg: dict[str, Any], rng: random.Random, stats: Stats) -> dict[str, Any] | None:
    """届いた手紙1つに答える。返すものが無い手紙には None。"""
    kind = msg.get("type")
    if kind == "hello":
        return {
            "protocol_version": PROTOCOL_VERSION,
            "name": NAME,
            "version": BRIDGE_VERSION,
            "observe": True,  # ほかの人の手も受け取る（R-010 の手札の推定に使う）
        }
    if kind == "before":
        stats.games += 1
        stats.my_color = msg.get("color")
        return None
    if kind == "decide":
        t0 = time.perf_counter()
        actions = msg.get("playable_actions") or []
        action = pick_action(msg.get("state") or {}, actions, rng)
        ms = (time.perf_counter() - t0) * 1000
        stats.decides += 1
        stats.total_ms += ms
        stats.max_ms = max(stats.max_ms, ms)
        return {"action": action}
    if kind == "after":
        w = msg.get("winning_color")
        key = "me" if w is not None and w == stats.my_color else str(w)
        stats.wins[key] = stats.wins.get(key, 0) + 1
        print(stats.line(), file=sys.stderr, flush=True)
        return None
    return None  # step と知らない種類は答えない（落ちない）


def run(
    inp: IO[str],
    out: IO[str],
    log_path: str | None = None,
    record_games: int = 2,
    seed: int | None = None,
) -> Stats:
    """inp から1行ずつ読み、答える手紙には out へ1行で答える。入力が終わったら数えを返す。"""
    rng = random.Random(seed)
    stats = Stats()
    rec = Recorder(log_path, record_games)
    try:
        for line in inp:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                print(f"[{NAME}] JSON でない行を飛ばした: {line[:80]}", file=sys.stderr)
                continue
            if not isinstance(msg, dict):
                continue
            reply = handle(msg, rng, stats)
            rec.write(msg, reply)
            if reply is not None:
                out.write(json.dumps(reply, separators=(",", ":")) + "\n")
                out.flush()
    finally:
        rec.close()
    return stats


def main() -> None:
    seed = os.environ.get("ISLE_BRIDGE_SEED")
    run(
        sys.stdin,
        sys.stdout,
        log_path=os.environ.get("ISLE_BRIDGE_LOG") or None,
        record_games=int(os.environ.get("ISLE_BRIDGE_RECORD_GAMES", "2")),
        seed=int(seed) if seed else None,
    )


if __name__ == "__main__":
    main()
