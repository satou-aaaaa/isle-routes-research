#!/usr/bin/env bash
# R-014: MCTS（読み96回・1巡）の候補の幅・UCB の係数・葉の値の温度を1つずつ変え、R-003 の MCTS 3人を相手に打つ。
# research-run.yml の shards=7 で並べる前提（番号は ${RESEARCH_OUT##*-}）。番号→設定:
#   0 top_k=3 / 1 top_k=8 / 2 c_ucb=0.25 / 3 c_ucb=1.0 / 4 temp=0.5 / 5 temp=2 / 6 既定（目安、R-008 の読み96回・1巡と同じ）
# 盤100枚×席4通り=400局を、譲る合図（$RESEARCH_YIELD_FILE）を見られるよう10枚ずつに分けて打つ。
#   使い方: bash scripts/r014_sweep.sh [盤の数=100] [番号（省くと RESEARCH_OUT の末尾）]
set -euo pipefail
BOARDS="${1:-100}"
OUT="${RESEARCH_OUT:?RESEARCH_OUT が要る（research-run.yml が渡す）}"
SHARD="${2:-${OUT##*-}}"
case "$SHARD" in ''|*[!0-9]*) SHARD=6 ;; esac
case "$SHARD" in
  0) OPT=(--top-k 3) ;;
  1) OPT=(--top-k 8) ;;
  2) OPT=(--c-ucb 0.25) ;;
  3) OPT=(--c-ucb 1.0) ;;
  4) OPT=(--temp 0.5) ;;
  5) OPT=(--temp 2) ;;
  6) OPT=() ;;
  *) echo "番号は 0〜6（$SHARD）"; exit 2 ;;
esac
echo "shard: $SHARD  opts: ${OPT[*]:-既定}  boards: $BOARDS" | tee "$OUT/setting.txt"
SEED0=300000  # mcts_match.py の MATCH_SEED と同じ（R-008 と同じ盤）
CHUNK=10
done_boards=0
while [ "$done_boards" -lt "$BOARDS" ]; do
  if [ -n "${RESEARCH_YIELD_FILE:-}" ] && [ -e "$RESEARCH_YIELD_FILE" ]; then
    echo "yielded at boards=$done_boards" | tee -a "$OUT/setting.txt"
    break
  fi
  n=$((BOARDS - done_boards < CHUNK ? BOARDS - done_boards : CHUNK))
  python scripts/mcts_match.py --games "$n" --seed $((SEED0 + done_boards)) --workers "$(nproc)" \
    --sims 96 --depth 1 --opp mcts "${OPT[@]}" --out "$OUT/part$(printf %03d "$done_boards")"
  done_boards=$((done_boards + n))
done
python - "$OUT" <<'PY'
import json, math, sys
from pathlib import Path
out = Path(sys.argv[1])
recs = [json.loads(l) for p in sorted(out.glob("part*/games.jsonl")) for l in p.open()]
opts = json.loads(next(out.glob("part*/summary.json")).read_text())["opts"] if recs else {}
n = len(recs)
w = sum(r["win"] for r in recs)
rate = w / n if n else 0.0
se = math.sqrt(max(rate * (1 - rate), 1e-9) / n) if n else 0.0
res = {
    "opts": opts, "games": n, "wins": w, "win_rate": round(rate, 4),
    "ci95": [round(rate - 1.96 * se, 4), round(rate + 1.96 * se, 4)],
    "avg_vp": round(sum(r["vp"][r["seat"]] for r in recs) / n, 2) if n else 0,
    "seat_wins": [sum(r["win"] for r in recs if r["seat"] == k) for k in range(4)],
    "avg_seconds_per_game": round(sum(r["seconds"] for r in recs) / n, 2) if n else 0,
}
(out / "summary.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n")
print(json.dumps(res, ensure_ascii=False))
PY
