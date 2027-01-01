"""R-018: 自己対戦ループの1世代（自己対戦 → 葉の評価の重みを学ぶ → チャンピオンと判定）。

    python scripts/r018_gen.py selfplay --games 400 --sims 24 --out runs/r018
    python scripts/r018_gen.py fit --out runs/r018
    python scripts/r018_gen.py gate --boards 100 --sims 48 --out runs/r018
    python scripts/r018_gen.py all --out runs/r018          # 3つを続けて

中身は src/isle/learn.py。チャンピオンは models/champion.json（無ければ手で決めた重み）。
自己対戦の盤は 500000〜、判定の盤は gate.py と同じ 900000〜（学習に使わない盤）。
判定は「学んだ重みを葉だけに使う MCTS 1人 対 チャンピオンの MCTS 3人」を盤ごとに席4通りで打つ。
95% の幅の下の端が 25% を超えたら交代の条件を満たす（この回はまだ models/ を書き換えない）。
譲る合図（$RESEARCH_YIELD_FILE）があれば、盤の区切りで書き終えて止まる。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from isle.arena import play_game  # noqa: E402
from isle.features import FEATURES  # noqa: E402
from isle.learn import fit_conditional_logit, log_loss, snapshots  # noqa: E402
from isle.mcts import MCTSAgent  # noqa: E402
from isle.models import load  # noqa: E402

SELFPLAY_SEED = 500000
GATE_SEED = 900000
RIDGES = (0.01, 0.1, 1.0, 10.0)
STRIDE = 4  # 手番の初めの局面を4つに1つ使う（1巡に約1つ。近い局面はほぼ同じで、学習を速くする）


def _yielded() -> bool:
    f = os.environ.get("RESEARCH_YIELD_FILE")
    return bool(f) and Path(f).exists()


def _selfplay_one(job):
    s, sims, champ = job
    agents = [MCTSAgent(champ, seed=s * 31 + j, sims=sims) for j in range(4)]
    rows, winner = snapshots(agents, s)
    return {"seed": s, "winner": winner, "rows": rows}


def selfplay(out: Path, games: int, sims: int, workers: int) -> None:
    champ = load("champion")
    path = out / "selfplay.jsonl"
    done = set()
    if path.exists():
        done = {json.loads(line)["seed"] for line in path.open(encoding="utf-8")}
    jobs = [(SELFPLAY_SEED + i, sims, champ) for i in range(games) if SELFPLAY_SEED + i not in done]
    t = time.time()
    with ProcessPoolExecutor(workers) as ex, path.open("a", encoding="utf-8") as f:
        for k, rec in enumerate(ex.map(_selfplay_one, jobs), 1):
            f.write(json.dumps(rec) + "\n")
            if k % 20 == 0:
                print(f"自己対戦 {k}/{len(jobs)} {time.time() - t:.0f}秒", flush=True)
            if _yielded():
                print("譲る合図で止める", flush=True)
                ex.shutdown(cancel_futures=True)
                break


def _load_data(out: Path):
    games = [json.loads(line) for line in (out / "selfplay.jsonl").open(encoding="utf-8")]
    return [g for g in games if g["winner"] is not None]


def fit(out: Path) -> dict:
    champ = list(load("champion"))
    games = _load_data(out)
    rng = random.Random(0)
    rng.shuffle(games)
    k = len(games) // 5
    held, train = games[:k], games[k:]

    def flat(gs):
        return [(row, g["winner"]) for g in gs for row in g["rows"][::STRIDE]]

    tr, va = flat(train), flat(held)
    res = {
        "games": len(games),
        "positions": len(tr) + len(va),
        "champion_val_loss": round(log_loss(va, champ), 5),
        "uniform_loss": round(math.log(4), 5),
        "ridges": {},
    }
    best = None
    for r in RIDGES:
        w = fit_conditional_logit(tr, champ, r)
        loss = log_loss(va, w)
        res["ridges"][str(r)] = round(loss, 5)
        print(f"ridge {r}: 検証の対数損失 {loss:.4f}", flush=True)
        if best is None or loss < best[0]:
            best = (loss, r)
    res["ridge"] = best[1]
    w = fit_conditional_logit(tr + va, champ, best[1])
    res["weights"] = dict(zip(FEATURES, (round(x, 4) for x in w), strict=True))
    res["champion"] = dict(zip(FEATURES, champ, strict=True))
    body = {"features": list(FEATURES), "weights": w, "method": "r018-conditional-logit"}
    (out / "candidate.json").write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8")
    (out / "fit.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps({k: v for k, v in res.items() if k not in ("weights", "champion")}))
    return res


def _gate_board(job):
    s, sims, champ, cand = job
    out = []
    for seat in range(4):
        agents = [
            MCTSAgent(champ, seed=s * 31 + j, sims=sims, leaf_weights=cand if j == seat else None)
            for j in range(4)
        ]
        rec = play_game(agents, s, record=False)
        out.append({"seed": s, "seat": seat, "winner": rec["winner"], "vp": rec["vp"]})
    return out


def gate(out: Path, boards: int, sims: int, workers: int) -> dict:
    champ = tuple(load("champion"))
    cand = tuple(json.loads((out / "candidate.json").read_text(encoding="utf-8"))["weights"])
    path = out / "gate.jsonl"
    done = set()
    if path.exists():
        done = {json.loads(line)["seed"] for line in path.open(encoding="utf-8")}
    jobs = [(GATE_SEED + i, sims, champ, cand) for i in range(boards) if GATE_SEED + i not in done]
    t = time.time()
    with ProcessPoolExecutor(workers) as ex, path.open("a", encoding="utf-8") as f:
        for k, part in enumerate(ex.map(_gate_board, jobs), 1):
            for r in part:
                f.write(json.dumps(r) + "\n")
            if k % 10 == 0:
                print(f"判定 {k}/{len(jobs)}盤 {time.time() - t:.0f}秒", flush=True)
            if _yielded():
                print("譲る合図で止める", flush=True)
                ex.shutdown(cancel_futures=True)
                break
    recs = [json.loads(line) for line in path.open(encoding="utf-8")]
    n = len(recs)
    wins = sum(r["winner"] == r["seat"] for r in recs)
    rate = wins / n
    se = math.sqrt(max(rate * (1 - rate), 1e-9) / n)
    res = {
        "games": n,
        "wins": wins,
        "win_rate": round(rate, 4),
        "ci95": [round(rate - 1.96 * se, 4), round(rate + 1.96 * se, 4)],
        "avg_vp": round(sum(r["vp"][r["seat"]] for r in recs) / n, 2),
        "no_winner": sum(r["winner"] is None for r in recs),
        "seat_wins": [
            sum(r["winner"] == r["seat"] for r in recs if r["seat"] == k) for k in range(4)
        ],
        "sims": sims,
        "promote": rate - 1.96 * se > 0.25,
    }
    (out / "gate.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n")
    print(json.dumps(res, ensure_ascii=False))
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selfplay", "fit", "gate", "all"])
    ap.add_argument("--out", default=os.environ.get("RESEARCH_OUT", "runs/r018"))
    ap.add_argument("--games", type=int, default=400, help="自己対戦の局数")
    ap.add_argument("--selfplay-sims", type=int, default=24)
    ap.add_argument("--boards", type=int, default=100, help="判定の盤の数（対局はその4倍）")
    ap.add_argument("--sims", type=int, default=48, help="判定の読みの数")
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.cmd in ("selfplay", "all"):
        selfplay(out, args.games, args.selfplay_sims, args.workers)
    if args.cmd in ("fit", "all") and not _yielded():
        fit(out)
    if args.cmd in ("gate", "all") and not _yielded():
        gate(out, args.boards, args.sims, args.workers)


if __name__ == "__main__":
    main()
