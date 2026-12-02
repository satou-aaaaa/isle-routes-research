#!/usr/bin/env bash
# 比較相手（公開の強い AI、GPL）を決まった版で入れ、橋渡し（src/isle/bridge.py）を1席にして対局させ、
# 届いた JSON を $RESEARCH_OUT に記録する（R-015）。外のコードはコンテナでは動かさず、
# Actions の research-run.yml からだけ動かす（docs/EXPERIMENTS.md 2026-11-20 R-004）。
#   使い方: bash scripts/bridge_record.sh [局数=2]
set -euo pipefail
NUM="${1:-2}"
OUT="${RESEARCH_OUT:?RESEARCH_OUT が要る（research-run.yml が渡す）}"
REV=ecf9311  # R-004 で読んだコミット（版 3.3.0）
python -m pip install -q "git+https://github.com/bcollazo/catanatron@${REV}"
python -m pip show catanatron | sed -n '1,2p' | tee "$OUT/opponent_version.txt"
echo "commit: $REV" >> "$OUT/opponent_version.txt"
export ISLE_BRIDGE_LOG="$OUT/messages.jsonl.gz"
export ISLE_BRIDGE_RECORD_GAMES="$NUM"
export ISLE_BRIDGE_SEED=1
# 席を変えた2通り（こちらが最後・最初）で打ち、どちらの並びの JSON も残す
catanatron-play --bot 'ISLE=exec:python -m isle.bridge' \
  --players 'AB:2,AB:2,AB:2,ISLE:timeout_ms=5000' --num "$NUM" \
  --output "$OUT/games_last" --output-format json 2>&1 | tee "$OUT/play_last.txt"
catanatron-play --bot 'ISLE=exec:python -m isle.bridge' \
  --players 'ISLE:timeout_ms=5000,AB:2,AB:2,AB:2' --num "$NUM" \
  --output "$OUT/games_first" --output-format json 2>&1 | tee "$OUT/play_first.txt"
# 置き換え（時間切れ・反則で乱数の手になった）の知らせが出ていないか
if grep -E "playing random legal actions|gave up after" "$OUT"/play_*.txt; then
  echo "forfeits: あり" | tee -a "$OUT/summary.txt"
else
  echo "forfeits: 0" | tee -a "$OUT/summary.txt"
fi
python - "$OUT/messages.jsonl.gz" <<'PY' | tee -a "$OUT/summary.txt"
import collections, gzip, json, sys
n = collections.Counter()
kinds = collections.Counter()
for line in gzip.open(sys.argv[1], "rt", encoding="utf-8"):
    row = json.loads(line)
    t = row["msg"].get("type")
    n[t] += 1
    if t == "decide":
        for a in row["msg"]["playable_actions"]:
            kinds[a[1]] += 1
    if t == "step":
        kinds["step:" + row["msg"]["action"][1]] += 1
print("messages:", dict(n))
print("action kinds:", dict(sorted(kinds.items())))
PY
