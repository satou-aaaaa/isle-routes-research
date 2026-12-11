#!/usr/bin/env bash
# 比較相手（公開の強い AI、GPL）を決まった版で入れ、AlphaBeta（深さ2）3人＋こちらの AI 1人（橋渡し）で
# 席を4通りに回して打ち、置き換え（時間切れ・反則で相手が乱数の手にした回数）と勝ちを数える（R-011）。
# 外のコードはコンテナでは動かさず、Actions の research-run.yml からだけ動かす（docs/EXPERIMENTS.md 2026-11-20 R-004）。
#   使い方: bash scripts/bridge_match.sh [1つの並びの局数=5] [こちらの AI=greedy_win]
# 結果: $RESEARCH_OUT/summary.txt（並びごとの勝ち・置き換え・fallbacks・errors）、play_<並び>.txt、games_<並び>/
set -euo pipefail
NUM="${1:-5}"
AI="${2:-greedy_win}"
OUT="${RESEARCH_OUT:?RESEARCH_OUT が要る（research-run.yml が渡す）}"
REV=ecf9311  # R-004 で読んだコミット（版 3.3.0）
python -m pip install -q "git+https://github.com/bcollazo/catanatron@${REV}"
python -m pip show catanatron | sed -n '1,2p' | tee "$OUT/opponent_version.txt"
echo "commit: $REV" >> "$OUT/opponent_version.txt"
export ISLE_BRIDGE_AI="$AI"
export ISLE_BRIDGE_SEED=11
echo "ai: $AI  games_per_seat: $NUM" | tee "$OUT/summary.txt"
ISLE='ISLE:timeout_ms=5000'
for seat in 0 1 2 3; do
  if [ -n "${RESEARCH_YIELD_FILE:-}" ] && [ -e "$RESEARCH_YIELD_FILE" ]; then
    echo "yielded before seat $seat" | tee -a "$OUT/summary.txt"
    break
  fi
  players=()
  for i in 0 1 2 3; do
    if [ "$i" = "$seat" ]; then players+=("$ISLE"); else players+=("AB:2"); fi
  done
  list=$(IFS=,; echo "${players[*]}")
  t0=$(date +%s)
  catanatron-play --bot 'ISLE=exec:python -m isle.bridge' \
    --players "$list" --num "$NUM" \
    --output "$OUT/games_seat$seat" --output-format json > "$OUT/play_seat$seat.txt" 2>&1 || true
  t1=$(date +%s)
  forfeits=$(grep -cE "playing random legal actions|gave up after" "$OUT/play_seat$seat.txt" || true)
  last=$(grep -E "^\[isle-bridge\] games=" "$OUT/play_seat$seat.txt" | tail -n 1 || true)
  bad=$(grep -cE "こちらの AI で選べなかった|盤を写せなかった" "$OUT/play_seat$seat.txt" || true)
  echo "seat$seat players=$list secs=$((t1 - t0)) forfeits=$forfeits bridge_errors_logged=$bad" | tee -a "$OUT/summary.txt"
  echo "  $last" | tee -a "$OUT/summary.txt"
done
# 全体の数え（橋渡しは局ごとにプロセスが起こし直されることがあるので、局ごとの after の行を足す）
python - "$OUT" <<'PY' | tee -a "$OUT/summary.txt"
import glob, json, re, sys
out = sys.argv[1]
games = me = fb = er = 0
for path in sorted(glob.glob(f"{out}/play_seat*.txt")):
    prev = None
    for line in open(path, encoding="utf-8", errors="replace"):
        m = re.match(r"\[isle-bridge\] games=(\d+) decides=\d+ .*fallbacks=(\d+) errors=(\d+) wins=(\{.*\})", line)
        if not m:
            continue
        g, f, e, w = int(m[1]), int(m[2]), int(m[3]), json.loads(m[4])
        if prev is not None and g > prev[0]:  # 同じプロセスの続き: 差だけ足す
            games += g - prev[0]; fb += f - prev[1]; er += e - prev[2]; me += w.get("me", 0) - prev[3]
        else:
            games += g; fb += f; er += e; me += w.get("me", 0)
        prev = (g, f, e, w.get("me", 0))
print(f"total: games={games} my_wins={me} fallbacks={fb} errors={er}")
PY
