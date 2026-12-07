#!/bin/bash
# Full bake into $1 (default bake), sampling GPU use to $1/gpu.txt.
set -e
W=$(cd "$(dirname "$0")" && pwd)
OUT=$W/${1:-bake}
mkdir -p "$OUT"
[ -f "$OUT/faces.json" ] || { echo "run bake.py --faces first" >&2; exit 1; }
. "$W/venv-gpu/bin/gpu-env"
nvidia-smi --query-gpu=timestamp,utilization.gpu,power.draw --format=csv,noheader,nounits -l 1 > "$OUT/gpu.txt" &
SAMPLER=$!
trap 'kill $SAMPLER 2>/dev/null' EXIT
cd "$W/pipeline"
"$W/venv-gpu/bin/python" -u bake.py "$W/pipeline/wav-all" "$OUT" 2>&1 | grep --line-buffered -v constant_folding > "$OUT/bake.log"
