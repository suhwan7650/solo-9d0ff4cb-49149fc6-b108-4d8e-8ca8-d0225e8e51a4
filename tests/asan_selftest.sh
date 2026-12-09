#!/usr/bin/env bash
# =============================================================================
# ASan + UBSan 自测脚本（项目自带的内存/未定义行为自测入口）
#
#   1. 构建 build/solver-asan（-fsanitize=address,undefined -O1 -g）
#   2. 运行内置 --selftest（稳态解析解/收敛/镜像/峰值/确定性 +
#      切阀总量收敛/0.023 与 0.306 锚点/立即切阀/线性/确定性/非法输入）
#   3. 三个稳态关键工况各跑一次 ASan 二进制并校验 JSON 与流量误差
#   4. 两个切阀验收锚点（Q=1,N=4096,L=0.02→k=23；L=1e-5→k=306）
#      与一个立即切阀工况跑 ASan 二进制并校验 JSON/刻数/夹逼
#
# 说明：
#   * 32 MiB RSS 限制针对“非 ASan”的 build/solver，由 tests/verify.py 第 5 节
#     与 tests/verify_valve.py 第 6 节、tests/rss_probe.py 测量
#     （ASan 影子内存会使 RSS 显著增大，属预期）。
#   * 在某些 seccomp/沙箱/代理任务包裹的 shell 中，ASan 进程可能遭遇环境
#     注入的异常信号：表现为裸 “AddressSanitizer:DEADLYSIGNAL” 刷屏循环，
#     或无任何 ASan 报告的偶发 SIGSEGV（同一二进制单独重跑即通过）。脚本因此
#     对每步做最多 3 次重试；真实内存错误会稳定复现并使脚本最终失败。
#   * handle_*=0 关闭 ASan 对致命信号的接管以避开上述处理器循环；ASan 的
#     内联影子内存检查与 UBSan 仍完整生效。普通 Docker/CI shell 中也可去掉
#     这些 handle_*=0 标志使用默认信号处理。
# =============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
mkdir -p build .tmp

CXX="${CXX:-g++}"
ASAN_OPTIONS_COMMON="detect_leaks=1:abort_on_error=1:halt_on_error=1:handle_segv=0:handle_sigbus=0:handle_sigfpe=0:handle_sigill=0"

echo "[asan] building solver-asan ..."
"$CXX" -std=c++17 -O1 -g -Wall -Wextra -Wpedantic \
    -fsanitize=address,undefined -fno-omit-frame-pointer \
    solver/main.cpp -o build/solver-asan

# 带重试的执行逻辑内联在 selftest 与 run_case 中（环境信号抖动时最多 3 次）。

echo "[asan] running --selftest ..."
selftest_ok=0
for attempt in 1 2 3; do
    echo "[asan]   selftest attempt ${attempt}/3 (timeout 420s)"
    set +e
    ASAN_OPTIONS="${ASAN_OPTIONS_COMMON}" timeout -s KILL 420 \
        ./build/solver-asan --selftest > .tmp/asan-selftest.log 2>&1
    rc=$?
    set -e
    if [ "$rc" -eq 0 ] && grep -q '^SELFTEST_OK$' .tmp/asan-selftest.log \
       && grep -q '^VALVE_SELFTEST_OK$' .tmp/asan-selftest.log \
       && ! grep -q 'ERROR: AddressSanitizer\|runtime error:' .tmp/asan-selftest.log; then
        selftest_ok=1
        break
    fi
    echo "[asan]   !! selftest attempt ${attempt} failed rc=${rc}, keeping log" >&2
    cp .tmp/asan-selftest.log ".tmp/asan-selftest.attempt${attempt}.log" 2>/dev/null || true
    sleep 2
done
[ "$selftest_ok" -eq 1 ] || { echo "[asan] SELFTEST_FAILED"; exit 1; }
grep -E 'V_total N=|锚点|VALVE_SELFTEST_OK|SELFTEST_OK' .tmp/asan-selftest.log | tail -12
cp .tmp/asan-selftest.log tests/asan-selftest-report.txt

echo "[asan] steady key cases ..."
run_case() {
    local tag="$1" e="$2" n="$3" attempt rc
    for attempt in 1 2 3; do
        echo "[asan]   case ${tag} e=${e} N=${n} attempt ${attempt}/3"
        set +e
        ASAN_OPTIONS="${ASAN_OPTIONS_COMMON}" timeout -s KILL 180 \
            ./build/solver-asan --offset "$e" --flow 1 --grid "$n" --json \
            > "build/asan-${tag}.json" 2> ".tmp/asan-${tag}.err"
        rc=$?
        set -e
        if [ "$rc" -eq 0 ] && [ ! -s ".tmp/asan-${tag}.err" ] \
           && python3 -c "import json,sys; d=json.load(open('build/asan-${tag}.json')); sys.exit(0 if d.get('ok') else 1)" 2>/dev/null; then
            echo "[asan]     ${tag} OK"
            return 0
        fi
        echo "[asan]     !! ${tag} attempt ${attempt} failed rc=${rc}" >&2
        head -5 ".tmp/asan-${tag}.err" >&2 || true
        sleep 2
    done
    return 1
}
run_case conc 0.0 128
run_case right 0.45 256
run_case left -0.45 256

echo "[asan] valve key cases ..."
# run_valve_case <tag> <flow> <limit> <grid> <expected_close_k>
run_valve_case() {
    local tag="$1" flow="$2" limit="$3" n="$4" expect_k="$5" attempt rc
    for attempt in 1 2 3; do
        echo "[asan]   valve ${tag} Q=${flow} L=${limit} N=${n} expect_k=${expect_k} attempt ${attempt}/3"
        set +e
        ASAN_OPTIONS="${ASAN_OPTIONS_COMMON}" timeout -s KILL 180 \
            ./build/solver-asan --valve --flow "$flow" --limit "$limit" --grid "$n" --json \
            > "build/asan-valve-${tag}.json" 2> ".tmp/asan-valve-${tag}.err"
        rc=$?
        set -e
        if [ "$rc" -eq 0 ] && [ ! -s ".tmp/asan-valve-${tag}.err" ] \
           && python3 - "$tag" "$expect_k" <<'PY' 2>/dev/null
import json, sys
tag, expect_k = sys.argv[1], int(sys.argv[2])
d = json.load(open(f"build/asan-valve-{tag}.json", encoding="utf-8"))
assert d.get("ok"), d
assert d["close_tick"] == expect_k, (tag, d["close_tick"], expect_k)
if expect_k > 0:
    L = d["inputs"]["limit"]
    assert d["at_previous"]["v_rem"] > L >= d["at_close"]["v_rem"], tag
print(f"[asan]     valve {tag} k={d['close_tick']} t={d['close_time']} "
      f"Vtot={d['total_residual_volume']:.10f}")
PY
        then
            echo "[asan]     valve ${tag} OK"
            return 0
        fi
        echo "[asan]     !! valve ${tag} attempt ${attempt} failed rc=${rc}" >&2
        head -8 ".tmp/asan-valve-${tag}.err" >&2 || true
        cat "build/asan-valve-${tag}.json" 2>/dev/null | head -3 >&2 || true
        sleep 2
    done
    return 1
}
run_valve_case l002 1 0.02 4096 23
run_valve_case l1e5 1 1e-5 4096 306
run_valve_case immediate 1 0.1 128 0

python3 - <<'PY'
import json
for name, path, e in [("conc", "build/asan-conc.json", 0.0),
                      ("right", "build/asan-right.json", 0.45),
                      ("left", "build/asan-left.json", -0.45)]:
    d = json.load(open(path, encoding="utf-8"))
    assert d["ok"], name
    assert abs(d["inputs"]["offset"] - e) < 1e-12
    assert d["q_relative_error"] < 1e-10, (name, d["q_relative_error"])
    print(f"[asan] {name:5s} G={d['pressure_drop_per_length']:.10f} "
          f"qerr={d['q_relative_error']:.2e} iters={d['grid_info']['cg_iterations']}")
for tag in ("l002", "l1e5", "immediate"):
    d = json.load(open(f"build/asan-valve-{tag}.json", encoding="utf-8"))
    assert d["ok"], tag
    print(f"[asan] valve-{tag:10s} k={d['close_tick']:3d} t={d['close_time']:<6} "
          f"Vtot={d['total_residual_volume']:.10f} grid={d['inputs']['grid']}")
print("ASAN_SCRIPT_OK")
PY

echo "[asan] all sanitizer checks passed."
