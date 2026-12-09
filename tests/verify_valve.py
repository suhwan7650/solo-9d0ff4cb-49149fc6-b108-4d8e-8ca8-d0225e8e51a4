#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
切阀试算模块专项端到端核验（仅用 Python 标准库）：

  1. 总量收敛：Q=1 时 N=64/128/4096 的总余液量对照参考值 0.03667324
     （N=128 相对误差 < 0.1% 且小于 N=64；N=4096 高精度）；
  2. 规定锚点（N=4096, Q=1）：L=0.02 → 第 23 刻 t=0.023；
     L=1e-5 → 第 306 刻 t=0.306；且该刻/上一刻 V_rem 夹住上限；
  3. 总量达标立即切阀（L=0.1@Q=1、L=0.02@Q=0.5、L=0.1@Q=2）；
  4. 输入域边界工况可算、N=4096 锚点进程 60 s 内返回；
  5. 同工况两次原始 JSON 逐字节一致；非法 CLI 参数非零退出；
  6. rss_probe.py 测 N=4096 切阀进程峰值 RSS ≤ 32 MiB；
  7. 可选 --url http://127.0.0.1:5000：/api/valve HTTP 契约、
     中文 400 错误与恢复、/api/meta 切阀样例、旧 /api/solve 回归。

用法:
  python3 tests/verify_valve.py --solver build/solver
  python3 tests/verify_valve.py --solver build/solver --url http://127.0.0.1:5000
"""
import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VREF = 0.03667324
RSS_LIMIT_KB = 32 * 1024
TIME_LIMIT_S = 60.0


class Report:
    def __init__(self):
        self.failures = []
        self.checks = 0

    def check(self, cond, msg):
        self.checks += 1
        print(f"  [{'PASS' if cond else 'FAIL'}] {msg}")
        if not cond:
            self.failures.append(msg)

    def section(self, title):
        print(f"\n=== {title} ===")


def run_valve_json(solver, flow, limit, grid, timeout=120):
    t0 = time.time()
    proc = subprocess.run(
        [solver, "--valve", "--flow", repr(flow), "--limit", repr(limit),
         "--grid", str(grid), "--json"],
        capture_output=True, text=True, timeout=timeout,
    )
    dt = time.time() - t0
    if proc.returncode != 0:
        raise RuntimeError(f"solver rc={proc.returncode} stderr={proc.stderr[-400:]}")
    data = json.loads(proc.stdout)
    if not data.get("ok"):
        raise RuntimeError(f"solver ok=false: {data.get('error')}")
    return data, proc.stdout, dt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--solver", default=os.path.join(ROOT, "build", "solver"))
    ap.add_argument("--url", default=None)
    args = ap.parse_args()

    rep = Report()
    print(f"repo root: {ROOT}\nsolver   : {args.solver}")

    # ---------- 1. 总量网格收敛 ----------
    rep.section("1. 总余液量 vs 参考值 0.03667324（Q=1）")
    totals = {}
    errs = {}
    for n in (64, 128, 4096):
        d, raw, dt = run_valve_json(args.solver, 1.0, 1e-5, n)
        totals[n] = d["total_residual_volume"]
        errs[n] = abs(totals[n] - VREF) / VREF
        print(f"  N={n:5d} Vtotal={totals[n]:.12f} relerr={errs[n]:.3e} "
              f"close_k={d['close_tick']} {dt:.3f}s")
    rep.check(errs[128] < 1e-3, f"N=128 相对误差 {errs[128]:.3e} < 0.1%")
    rep.check(errs[128] < errs[64],
             f"N=128 误差 {errs[128]:.3e} < N=64 误差 {errs[64]:.3e}")
    rep.check(errs[4096] < 1e-6, f"N=4096 相对误差 {errs[4096]:.3e} < 1e-6")

    # ---------- 2. 规定锚点 ----------
    rep.section("2. 4096 格锚点切阀时刻（Q=1）")
    anchor_specs = [
        (0.02, 23, 0.023),
        (1e-5, 306, 0.306),
    ]
    anchors = {}
    for limit, expect_k, expect_t in anchor_specs:
        d, raw, dt = run_valve_json(args.solver, 1.0, limit, 4096)
        anchors[limit] = (d, raw, dt)
        print(f"  L={limit:g}: k={d['close_tick']} t={d['close_time']} "
              f"Vprev={d['at_previous']['v_rem']:.10e} Vclose={d['at_close']['v_rem']:.10e} "
              f"({dt:.3f}s)")
        rep.check(d["mode"] == "timed" and d["close_tick"] == expect_k,
                  f"L={limit:g} → 第 {expect_k} 刻（实际 k={d['close_tick']}）")
        rep.check(abs(d["close_time"] - expect_t) < 1e-9,
                  f"L={limit:g} 报切阀时刻 {d['close_time']} ≈ {expect_t:g}")
        vp, vc = d["at_previous"]["v_rem"], d["at_close"]["v_rem"]
        rep.check(vp > limit >= vc,
                  f"L={limit:g} 两刻夹住上限：V(prev)={vp:.6e} > L ≥ V(close)={vc:.6e}")
        rep.check(d["at_previous"]["k"] == expect_k - 1 and d["at_close"]["k"] == expect_k,
                  f"L={limit:g} 返回该刻与上一刻（k={expect_k} 与 {expect_k - 1}）")
        rep.check(dt < TIME_LIMIT_S, f"L={limit:g} 进程 {dt:.2f}s < 60s")
        rep.check(len(d["curve"]) == expect_k + 1,
                  f"L={limit:g} 曲线含 k=0..{expect_k} 共 {expect_k + 1} 点")

    # ---------- 3. 总量达标立即切阀 ----------
    rep.section("3. 总量达标 → 立即切阀（只列总量）")
    for q, L, n in [(1.0, 0.1, 4096), (0.5, 0.02, 128), (2.0, 0.1, 128)]:
        d, _, dt = run_valve_json(args.solver, q, L, n)
        print(f"  Q={q} L={L:g} N={n}: mode={d['mode']} Vtotal={d['total_residual_volume']:.10f}")
        rep.check(d["mode"] == "immediate" and d["immediate_close"] is True
                  and d["close_tick"] == 0 and d["at_previous"] is None,
                  f"Q={q} L={L:g} 总量 {d['total_residual_volume']:.6f} ≤ L → 立即切阀")
        rep.check(d["total_residual_volume"] <= L + 1e-15,
                  f"Q={q} L={L:g} 总余液量确实不超过上限")

    # ---------- 4. 输入域边界 ----------
    rep.section("4. 输入域边界工况（Q∈[0.5,2], L∈[1e-5,0.1]）")
    for q, L in [(0.5, 1e-5), (2.0, 1e-5), (0.5, 0.1), (2.0, 0.02)]:
        d, _, dt = run_valve_json(args.solver, q, L, 4096)
        print(f"  Q={q} L={L:g}: mode={d['mode']} k={d['close_tick']} "
              f"t={d['close_time']} Vtot={d['total_residual_volume']:.6f} ({dt:.2f}s)")
        rep.check(d["ok"] and dt < TIME_LIMIT_S,
                  f"边界工况 Q={q} L={L:g} N=4096 正常返回且 <60s")
    # 线性比例 sanity：Q=2 的总量 ≈ 2×Q=1（同 N=128）
    d1, _, _ = run_valve_json(args.solver, 1.0, 1e-5, 128)
    d2, _, _ = run_valve_json(args.solver, 2.0, 1e-5, 128)
    ratio = d2["total_residual_volume"] / d1["total_residual_volume"]
    rep.check(abs(ratio - 2.0) < 1e-10, f"总量对流量线性：Q=2/Q=1 总量比={ratio:.12f}≈2")

    # ---------- 5. 确定性 + CLI 非法参数 ----------
    rep.section("5. 确定性与 CLI 校验")
    _, raw_a, _ = run_valve_json(args.solver, 1.0, 1e-5, 4096)
    _, raw_b, _ = run_valve_json(args.solver, 1.0, 1e-5, 4096)
    rep.check(hashlib.sha256(raw_a.encode()).hexdigest()
              == hashlib.sha256(raw_b.encode()).hexdigest()
              and raw_a == raw_b, "同一锚点两次原始 JSON 逐字节一致")

    bad_cli = [
        ["--valve", "--flow", "0.4", "--limit", "0.02", "--grid", "4096", "--json"],
        ["--valve", "--flow", "2.1", "--limit", "0.02", "--grid", "4096", "--json"],
        ["--valve", "--flow", "1", "--limit", "0", "--grid", "4096", "--json"],
        ["--valve", "--flow", "1", "--limit", "1e-6", "--grid", "4096", "--json"],
        ["--valve", "--flow", "1", "--limit", "0.2", "--grid", "4096", "--json"],
        ["--valve", "--flow", "1", "--limit", "1e-5", "--grid", "256", "--json"],
        ["--valve", "--flow", "1", "--limit", "1e-5", "--grid", "64"],  # 缺 --json 也应工作
    ]
    for i, cmd in enumerate(bad_cli):
        p = subprocess.run([args.solver] + cmd, capture_output=True, text=True, timeout=60)
        if i < 6:
            rep.check(p.returncode != 0 and not p.stdout.strip().startswith("{"),
                     f"CLI 非法参数组 {i + 1} 非零退出且无 JSON 结果（rc={p.returncode}）")
        else:
            rep.check(p.returncode == 0 and "最早可切阀时刻" in p.stdout,
                      "无 --json 时中文文本输出正常")

    # ---------- 6. RSS ----------
    rep.section("6. N=4096 切阀求解进程峰值 RSS")
    probe = os.path.join(ROOT, "tests", "rss_probe.py")
    p = subprocess.run([sys.executable, probe, "--solver", args.solver,
                        "--mode", "valve", "--flow", "1", "--limit", "1e-5",
                        "--grid", "4096"],
                       capture_output=True, text=True, timeout=180)
    rss_line = [ln for ln in p.stdout.splitlines() if ln.startswith("RSS_KB=")]
    if p.returncode != 0 or not rss_line:
        rep.check(False, f"RSS 探针失败 rc={p.returncode} stderr={p.stderr[-300:]}")
    else:
        rss_kb = int(rss_line[-1].split("=", 1)[1])
        print(f"  peak RSS = {rss_kb} KiB = {rss_kb / 1024:.2f} MiB (limit 32 MiB)")
        rep.check(0 < rss_kb <= RSS_LIMIT_KB,
                  f"切阀 N=4096 峰值 RSS {rss_kb / 1024:.2f} MiB ≤ 32 MiB")

    # ---------- 7. HTTP ----------
    if args.url:
        rep.section(f"7. HTTP 网页契约 @ {args.url}")
        http_suite(rep, args.url.rstrip("/"))

    print(f"\n==== 切阀核验汇总：{rep.checks - len(rep.failures)}/{rep.checks} 项通过 ====")
    if rep.failures:
        print("VERIFY_VALVE_FAILED")
        for m in rep.failures:
            print("  - " + m)
        return 1
    print("VERIFY_VALVE_ALL_OK")
    return 0


def http_request(url, payload=None, method="POST"):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = resp.read().decode("utf-8")
            return resp.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = {"raw": body[:300]}
        return exc.code, parsed


def http_suite(rep, base):
    try:
        with urllib.request.urlopen(base + "/", timeout=15) as resp:
            html = resp.read().decode("utf-8", errors="replace")
        rep.check(resp.status == 200 and "切阀" in html and "valve" in html.lower(),
                  "GET / 页面包含切阀试算入口")
    except Exception as exc:  # noqa: BLE001
        rep.check(False, f"GET / 失败: {exc}")

    status, meta = http_request(base + "/api/meta", method="GET")
    rep.check(status == 200 and meta.get("ok")
              and meta.get("valve_limits", {}).get("grid") == [64, 128, 4096]
              and len(meta.get("valve_samples", [])) >= 3,
              "GET /api/meta 含切阀限界与样例")
    # 旧稳态契约不回归
    status, old = http_request(base + "/api/solve",
                               {"offset": 0.0, "flow": 1.0, "grid": 128})
    rep.check(status == 200 and old.get("ok") is True
              and abs(old["pressure_drop_per_length"] - 12.462) < 0.01,
              "旧 /api/solve 稳态同心样例仍正常")

    for q, L, n, ek in [(1.0, 0.02, 4096, 23), (1.0, 1e-5, 4096, 306)]:
        status, d = http_request(base + "/api/valve",
                                 {"flow": q, "limit": L, "grid": n})
        ok = status == 200 and d.get("ok") is True and d.get("close_tick") == ek
        rep.check(ok, f"HTTP /api/valve Q={q} L={L:g} N={n} → k={ek} "
                      f"(status={status}, k={d.get('close_tick')}, err={d.get('error')})")
        if ok:
            rep.check(d["at_previous"]["v_rem"] > L >= d["at_close"]["v_rem"],
                      f"HTTP 锚点 L={L:g} 两刻夹住上限")

    status, d = http_request(base + "/api/valve", {"flow": 1.0, "limit": 0.1, "grid": 128})
    rep.check(status == 200 and d.get("mode") == "immediate" and d.get("close_tick") == 0,
              "HTTP 总量达标 → immediate")

    bad = [
        ("flow 超上限", {"flow": 2.1, "limit": 0.02, "grid": 4096}),
        ("flow 超下限", {"flow": 0.4, "limit": 0.02, "grid": 4096}),
        ("limit 超上限", {"flow": 1.0, "limit": 0.2, "grid": 4096}),
        ("limit 超下限", {"flow": 1.0, "limit": 1e-6, "grid": 4096}),
        ("limit=0", {"flow": 1.0, "limit": 0, "grid": 4096}),
        ("grid 非法档", {"flow": 1.0, "limit": 0.02, "grid": 256}),
        ("缺 limit", {"flow": 1.0, "grid": 4096}),
        ("类型错误", {"flow": "x", "limit": 0.02, "grid": 4096}),
        ("NaN", {"flow": float("nan"), "limit": 0.02, "grid": 4096}),
        ("请求体非对象", [1, 2, 3]),
    ]
    for label, payload in bad:
        status, data = http_request(base + "/api/valve", payload)
        rep.check(status == 400 and data.get("ok") is False and bool(data.get("error")),
                  f"HTTP 非法输入「{label}」→ 400 中文错误")

    status, d = http_request(base + "/api/valve", {"flow": 1.0, "limit": 0.02, "grid": 4096})
    rep.check(status == 200 and d.get("ok") is True and d.get("close_tick") == 23,
              "越界后改回合法值可重新试算（恢复）")


if __name__ == "__main__":
    raise SystemExit(main())
