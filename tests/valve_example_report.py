#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
切阀试算样例结果打印与核对（供 tests/valve_api_examples.sh 管道调用）。

从 stdin 读取一次 POST /api/valve 的 JSON 响应；
环境变量 EXPECT_K 为该样例期望的 close_tick（0 表示立即切阀）。
"""
import json
import os
import sys


def main():
    expect_k = int(os.environ.get("EXPECT_K", "-1"))
    d = json.load(sys.stdin)
    if not d.get("ok"):
        print("  ERROR:", d.get("error"))
        return 1

    print(f"  总余液量 V_total      = {d['total_residual_volume']:.10f}")
    print(f"  模式                  = {d['mode']}")
    print(f"  最早可切阀时刻 t*     = {d['close_time']}  "
          f"(k={d['close_tick']}, Δt=0.001)")

    if d.get("at_previous"):
        p, c = d["at_previous"], d["at_close"]
        print(f"  上一刻 t={p['t']:.3f} k={p['k']:3d}  "
              f"V_rem = {p['v_rem']:.10e}  Q = {p['q']:.6e}")
        print(f"  该刻   t={c['t']:.3f} k={c['k']:3d}  "
              f"V_rem = {c['v_rem']:.10e}  Q = {c['q']:.6e}")
        limit = d["inputs"]["limit"]
        assert p["v_rem"] > limit >= c["v_rem"], "两刻 V_rem 未夹住上限 L"
    else:
        print("  总量达标 → 立即切阀，只列总量")

    assert d["close_tick"] == expect_k, (d["close_tick"], expect_k)
    print(f"  [PASS] close_tick={d['close_tick']} 符合预期 {expect_k}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
