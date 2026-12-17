#!/usr/bin/env bash
# R-012: 比較相手（公開の強い AI、GPL）の AlphaBeta（深さ2）3人＋こちらの AI 1人で何百局も打ち、勝率を測る。
# research-run.yml の shards で並べる前提（番号は ${RESEARCH_OUT##*-}）。shards=1 なら番号 0。
# 外のコードはコンテナでは動かさず、Actions の research-run.yml からだけ動かす（docs/EXPERIMENTS.md 2026-11-20 R-004）。
#   使い方: bash scripts/bridge_r012.sh isle <局数> [こちらの AI=mcts]   … AlphaBeta 3人＋こちら1人（並びは 番号%4 の位置）
#           bash scripts/bridge_r012.sh ab4  <局数>                      … 比べるため AlphaBeta 4人
# 比較相手の CLI は局ごとに座る順を混ぜるので、席ごとの勝率は局の記録（colors）と橋渡しの game の行から数える。
# まとめ: python scripts/r012_summary.py <runs のフォルダ>...
set -euo pipefail
MODE="${1:?isle か ab4}"
NUM="${2:?局数}"
AI="${3:-mcts}"
OUT="${RESEARCH_OUT:?RESEARCH_OUT が要る（research-run.yml が渡す）}"
SHARD="${OUT##*-}"
case "$SHARD" in ''|*[!0-9]*) SHARD=0 ;; esac
REV=ecf9311  # R-004 で読んだコミット（版 3.3.0）
python -m pip install -q "git+https://github.com/bcollazo/catanatron@${REV}"
python -m pip show catanatron | sed -n '1,2p' | tee "$OUT/opponent_version.txt"
echo "commit: $REV" >> "$OUT/opponent_version.txt"
export ISLE_BRIDGE_AI="$AI"
export ISLE_BRIDGE_SEED=$((1200 + SHARD))
players=()
if [ "$MODE" = isle ]; then
  pos=$((SHARD % 4))
  for i in 0 1 2 3; do
    if [ "$i" = "$pos" ]; then players+=('ISLE:timeout_ms=5000'); else players+=("AB:2"); fi
  done
elif [ "$MODE" = ab4 ]; then
  players=(AB:2 AB:2 AB:2 AB:2)
else
  echo "MODE は isle か ab4（$MODE）"; exit 2
fi
list=$(IFS=,; echo "${players[*]}")
echo "mode: $MODE  ai: $AI  shard: $SHARD  games: $NUM  players: $list" | tee "$OUT/summary.txt"
# 1回の CLI で全部打つと、譲る合図（$RESEARCH_YIELD_FILE）を見られないので、10局ずつに分ける
left=$NUM
part=0
t0=$(date +%s)
while [ "$left" -gt 0 ]; do
  if [ -n "${RESEARCH_YIELD_FILE:-}" ] && [ -e "$RESEARCH_YIELD_FILE" ]; then
    echo "yielded: left=$left" | tee -a "$OUT/summary.txt"
    break
  fi
  n=$(( left < 10 ? left : 10 ))
  catanatron-play --bot 'ISLE=exec:python -m isle.bridge' \
    --players "$list" --num "$n" \
    --output "$OUT/games" --output-format json >> "$OUT/play.txt" 2>&1 || true
  left=$((left - n))
  part=$((part + 1))
done
t1=$(date +%s)
forfeits=$(grep -cE "playing random legal actions|gave up after" "$OUT/play.txt" || true)
bad=$(grep -cE "こちらの AI で選べなかった|盤を写せなかった" "$OUT/play.txt" || true)
echo "secs=$((t1 - t0)) parts=$part forfeits=$forfeits bridge_errors_logged=$bad" | tee -a "$OUT/summary.txt"
python scripts/r012_summary.py "$OUT" | tee -a "$OUT/summary.txt"
