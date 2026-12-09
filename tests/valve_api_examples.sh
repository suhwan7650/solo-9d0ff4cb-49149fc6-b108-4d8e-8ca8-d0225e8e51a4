#!/usr/bin/env bash
# =============================================================================
# 停泵切阀试算 · 网页 API 试算样例（附交付）
#
# 前置：网页已启动。推荐：
#   docker compose up --build        # 然后本脚本默认访问 http://127.0.0.1:5000
# 或本机：
#   make && make web                 # 另开终端运行本脚本
#
# 用法：
#   bash tests/valve_api_examples.sh [BASE_URL]
# 例如：
#   bash tests/valve_api_examples.sh http://localhost:5000
#
# 四个样例与页面上的样例卡片一一对应；脚本会打印每个样例的关键结果，
# 并核对题目规定的锚点刻（0.023 / 0.306）与立即切阀行为。
# =============================================================================
set -euo pipefail

BASE="${1:-http://127.0.0.1:5000}"
cd "$(dirname "${BASH_SOURCE[0]}")/.."

echo "== 切阀试算样例，服务地址: $BASE =="
echo "== 健康检查 GET /api/meta =="
curl -fsS --max-time 10 "$BASE/api/meta" \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print('  ok=',d['ok'],' valve grids=',d['valve_limits']['grid'],' samples=',[s['id'] for s in d['valve_samples']])"

# run_sample <标签> <JSON 请求体> <期望 close_tick（0 表示立即）>
run_sample() {
  local tag="$1" body="$2" expect_k="$3"
  echo
  echo "------------------------------------------------------------"
  echo "样例: $tag"
  echo "请求: POST $BASE/api/valve"
  echo "  $body"
  local resp
  resp="$(curl -fsS --max-time 120 -H 'Content-Type: application/json' \
      -d "$body" "$BASE/api/valve")"
  # 响应 JSON 经 stdin 交给配套核对脚本；EXPECT_K 传入期望刻号
  printf '%s' "$resp" | EXPECT_K="$expect_k" \
      python3 tests/valve_example_report.py
}

# 样例 1：题目验收锚点 L=0.02，4096 格 → 0.023（k=23）
run_sample "锚点① Q=1, L=0.02, N=4096（期望 0.023）" \
  '{"flow": 1.0, "limit": 0.02, "grid": 4096}' 23

# 样例 2：题目验收锚点 L=1e-5，4096 格 → 0.306（k=306）
run_sample "锚点② Q=1, L=1e-5, N=4096（期望 0.306）" \
  '{"flow": 1.0, "limit": 0.00001, "grid": 4096}' 306

# 样例 3：总量达标（V_total≈0.0367 < 0.1）→ 立即切阀
run_sample "总量达标 Q=1, L=0.1, N=128（期望立即 k=0）" \
  '{"flow": 1.0, "limit": 0.1, "grid": 128}' 0

# 样例 4：小流量 Q=0.5，总余液≈0.0183 < 0.02 → 立即切阀
run_sample "小流量 Q=0.5, L=0.02, N=128（期望立即 k=0）" \
  '{"flow": 0.5, "limit": 0.02, "grid": 128}' 0

echo
echo "== 全部试算样例核对完成 =="
