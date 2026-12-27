#!/bin/sh
# 哈希检索对比实验：每个配置在独立数据目录下冷启动重建索引，再跑 900 口径评测。
# 不触碰线上的 data/hashing/index.db 与 hashing_state.json。
#
# 用法: sh exp_harness.sh <实验名> [hold] [KEY=VALUE ...]
#   hold          留出 20% 记录不参与训练，只在留出记录上评测（样本外指标）
#   KEY=VALUE     传给引擎的环境变量，例如 HASHING_CHANNEL_WEIGHTS=image=0.3
#
# 例: sh exp_harness.sh my_exp hold HASHING_WINDOW_TRAIN_MAX=2000 HASHING_TRAIN_MAX=2000
# 结果: data/hashing_exp/<实验名>/eval.json，日志在 data/hashing_exp/logs/
# 每个实验会生成约 130 MB 的临时索引（index.db + hashing_state.json），用完可删。
set -u
BE="$(cd "$(dirname "$0")/.." && pwd)"
PY="$BE/venv/Scripts/python.exe"
[ -x "$PY" ] || PY=python
LOG="$BE/data/hashing_exp/logs"
mkdir -p "$LOG"

name="$1"; shift
hold="0"; extra=""; envs=""
for tok in "$@"; do
  case "$tok" in
    hold) hold="0.2"; extra="--holdout-only" ;;
    *=*) envs="$envs $tok" ;;
    *) echo "unknown token $tok" >&2; exit 2 ;;
  esac
done
dir="$BE/data/hashing_exp/$name"
rm -rf "$dir"; mkdir -p "$dir"
echo "=== $name  hold=$hold env:$envs  start $(date +%H:%M:%S)" >> "$LOG/progress.log"
( cd "$BE" && env PYTHONHASHSEED=42 HASHING_HOLDOUT_RATIO="$hold" $envs \
    HASHING_DATA_DIR="$dir" \
    "$PY" -u scripts/eval_modality_matrix.py \
    --query-source corpus --sample 300 --seed 42 --rerank off --relevance raw \
    $extra --out "$dir/eval.json" > "$LOG/$name.log" 2>&1 )
echo "=== $name  exit=$?  end $(date +%H:%M:%S)" >> "$LOG/progress.log"
