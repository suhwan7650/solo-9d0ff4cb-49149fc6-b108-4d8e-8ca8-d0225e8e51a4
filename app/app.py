#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
套管冲洗 · 环空层流试算页（Flask 后端）

职责：
  * 提供试算页面与静态资源；
  * 稳态偏心模块：严格校验横向偏移 / 目标流量 / 网格档（越界只返回 400，
    不调用求解器），以子进程调用 C++ 求解器并透传 JSON；
  * 停泵切阀模块：校验停泵前流量 Q∈[0.5,2]、清水槽余液上限 L∈[1e-5,0.1]、
    径向格 N∈{64,128,4096}，调用同一 C++ 二进制的 --valve 模式；
  * 提供样例预设与元信息。

求解器路径可用环境变量 SOLVER_BIN 覆盖（Docker 中为 /app/solver/solver）。
"""

import json
import math
import os
import subprocess
import sys

# 本机无 root/pip 时，验证用 Flask 安装在仓库内 .localpylibs（已 gitignore）；
# 若该目录存在则加入 sys.path。Docker 镜像中不存在此目录，此段无副作用。
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LOCAL_PYLIBS = os.path.join(REPO_ROOT, ".localpylibs")
if os.path.isdir(_LOCAL_PYLIBS) and _LOCAL_PYLIBS not in sys.path:
    sys.path.insert(0, _LOCAL_PYLIBS)

from flask import Flask, jsonify, render_template, request  # noqa: E402

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

SOLVER_BIN = os.environ.get(
    "SOLVER_BIN", os.path.join(REPO_ROOT, "build", "solver")
)
SOLVER_TIMEOUT = float(os.environ.get("SOLVER_TIMEOUT", "60"))

OFFSET_MIN, OFFSET_MAX = -0.45, 0.45
FLOW_MIN, FLOW_MAX = 0.5, 2.0
GRID_CHOICES = (64, 128, 256)

# 停泵切阀模块的输入域（题目硬性规定）
VALVE_LIMIT_MIN, VALVE_LIMIT_MAX = 1e-5, 0.1
VALVE_GRID_CHOICES = (64, 128, 4096)
VALVE_TICK_DT = 0.001

# 附在页面上的三组稳态样例：流量均为 1，同心 + 左右极限偏心
SAMPLES = [
    {
        "id": "concentric",
        "title": "同心样例",
        "desc": "偏移 0 · 流量 1（对照解析解）",
        "offset": 0.0,
        "flow": 1.0,
    },
    {
        "id": "left-limit",
        "title": "左极限偏心",
        "desc": "偏移 −0.45 · 流量 1（内管贴左）",
        "offset": -0.45,
        "flow": 1.0,
    },
    {
        "id": "right-limit",
        "title": "右极限偏心",
        "desc": "偏移 +0.45 · 流量 1（内管贴右）",
        "offset": 0.45,
        "flow": 1.0,
    },
]

# 切阀试算样例（与题目验收锚点一致；expected_* 仅为卡片上的参考说明，
# 页面结果一律以 C++ 实时计算为准）
VALVE_SAMPLES = [
    {
        "id": "valve-l002",
        "title": "锚点 · 上限 0.02",
        "desc": "Q=1 · L=0.02 · 4096 格 → 参考 0.023 切阀（列 0.022/0.023 两刻）",
        "flow": 1.0,
        "limit": 0.02,
        "grid": 4096,
        "expected_close_time": 0.023,
    },
    {
        "id": "valve-l1e5",
        "title": "锚点 · 上限 1e-5",
        "desc": "Q=1 · L=1e-5 · 4096 格 → 参考 0.306 切阀（列 0.305/0.306 两刻）",
        "flow": 1.0,
        "limit": 1e-5,
        "grid": 4096,
        "expected_close_time": 0.306,
    },
    {
        "id": "valve-immediate",
        "title": "总量达标 · 立即切阀",
        "desc": "Q=1 · L=0.1 · 128 格（总余液≈0.0367 < 0.1，只列总量）",
        "flow": 1.0,
        "limit": 0.1,
        "grid": 128,
        "expected_close_time": 0.0,
    },
    {
        "id": "valve-lowflow",
        "title": "小流量 · 上限 0.02",
        "desc": "Q=0.5 · L=0.02 · 128 格（总余液≈0.0183 < 0.02，立即切阀）",
        "flow": 0.5,
        "limit": 0.02,
        "grid": 128,
        "expected_close_time": 0.0,
    },
]

app = Flask(__name__)


def _error(message: str, status: int = 400):
    return jsonify({"ok": False, "error": message}), status


def _as_finite_number(value, name: str):
    """把 JSON 数值严格转为 float；拒绝 bool、字符串、NaN/Inf。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"参数「{name}」必须是数字")
    fv = float(value)
    if not math.isfinite(fv):
        raise ValueError(f"参数「{name}」必须是有限数值")
    return fv


def validate_payload(data):
    """返回 (offset, flow, grid) 或抛出 ValueError（中文消息）。"""
    if not isinstance(data, dict):
        raise ValueError("请求体必须是 JSON 对象")

    if "offset" not in data or "flow" not in data or "grid" not in data:
        raise ValueError("缺少参数：需要 offset（横向偏移）、flow（目标流量）、grid（每方向格数）")

    offset = _as_finite_number(data["offset"], "横向偏移")
    flow = _as_finite_number(data["flow"], "目标流量")

    grid_raw = data["grid"]
    # 网格必须是 JSON 整数档（拒绝 64.0 之外的浮点？64.0 也是合法数值，宽容接受整数值）
    if isinstance(grid_raw, bool):
        raise ValueError("网格档无效：只能是 64、128 或 256")
    if isinstance(grid_raw, int):
        grid = grid_raw
    elif isinstance(grid_raw, float) and math.isfinite(grid_raw) and grid_raw.is_integer():
        grid = int(grid_raw)
    else:
        raise ValueError("网格档无效：只能是 64、128 或 256")

    if offset < OFFSET_MIN or offset > OFFSET_MAX:
        raise ValueError(
            f"横向偏移越界：{offset:g} 不在允许范围 [{OFFSET_MIN:g}, {OFFSET_MAX:g}] 内；"
            "请改回合法值后重新试算"
        )
    if flow < FLOW_MIN or flow > FLOW_MAX:
        raise ValueError(
            f"目标流量越界：{flow:g} 不在允许范围 [{FLOW_MIN:g}, {FLOW_MAX:g}] 内；"
            "请改回合法值后重新试算"
        )
    if grid not in GRID_CHOICES:
        raise ValueError(f"每方向格数只能是 64、128 或 256，收到 {grid}")

    return offset, flow, grid


def _as_grid_choice(data, name, choices):
    """网格档必须是 choices 之一；接受整数值浮点（如 4096.0），拒绝 bool/字符串。"""
    grid_raw = data.get(name)
    if isinstance(grid_raw, bool):
        raise ValueError(f"网格档无效：只能是 {'、'.join(map(str, choices))}")
    if isinstance(grid_raw, int):
        grid = grid_raw
    elif isinstance(grid_raw, float) and math.isfinite(grid_raw) and grid_raw.is_integer():
        grid = int(grid_raw)
    else:
        raise ValueError(f"网格档无效：只能是 {'、'.join(map(str, choices))}")
    if grid not in choices:
        raise ValueError(f"径向格数只能是 {'、'.join(map(str, choices))}，收到 {grid}")
    return grid


def validate_valve_payload(data):
    """返回 (flow, limit, grid) 或抛出 ValueError（中文消息）。"""
    if not isinstance(data, dict):
        raise ValueError("请求体必须是 JSON 对象")
    if "flow" not in data or "limit" not in data or "grid" not in data:
        raise ValueError("缺少参数：需要 flow（停泵前流量）、limit（清水槽余液上限）、grid（径向格数）")

    flow = _as_finite_number(data["flow"], "停泵前流量")
    limit = _as_finite_number(data["limit"], "清水槽余液上限")
    grid = _as_grid_choice(data, "grid", VALVE_GRID_CHOICES)

    if flow < FLOW_MIN or flow > FLOW_MAX:
        raise ValueError(
            f"停泵前流量越界：{flow:g} 不在允许范围 [{FLOW_MIN:g}, {FLOW_MAX:g}] 内；"
            "请改回合法值后重新试算"
        )
    if limit < VALVE_LIMIT_MIN or limit > VALVE_LIMIT_MAX:
        raise ValueError(
            f"清水槽余液上限越界：{limit:g} 不在允许范围 "
            f"[{VALVE_LIMIT_MIN:g}, {VALVE_LIMIT_MAX:g}] 内（即 1e-5～0.1）；"
            "请改回合法值后重新试算"
        )
    return flow, limit, grid


def run_solver(offset: float, flow: float, grid: int) -> dict:
    """调用 C++ 求解器并解析其 JSON 输出。"""
    if not os.path.exists(SOLVER_BIN):
        raise FileNotFoundError(f"求解器可执行文件不存在：{SOLVER_BIN}")

    cmd = [
        SOLVER_BIN,
        "--offset", repr(offset),
        "--flow", repr(flow),
        "--grid", str(grid),
        "--json",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=SOLVER_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"求解超过 {SOLVER_TIMEOUT:.0f} 秒超时")
    except OSError as exc:
        raise RuntimeError(f"无法启动求解器：{exc}")

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise RuntimeError(f"C++ 求解器退出码 {proc.returncode}：{detail}")

    try:
        result = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"求解器输出不是有效 JSON：{exc}; 输出片段：{proc.stdout[:200]!r}")

    if not result.get("ok"):
        raise RuntimeError(f"求解器返回失败：{result.get('error', '未知错误')}")
    return result


def run_valve_solver(flow: float, limit: float, grid: int) -> dict:
    """调用 C++ 求解器的 --valve 模式并解析其 JSON 输出。"""
    if not os.path.exists(SOLVER_BIN):
        raise FileNotFoundError(f"求解器可执行文件不存在：{SOLVER_BIN}")

    cmd = [
        SOLVER_BIN,
        "--valve",
        "--flow", repr(flow),
        "--limit", repr(limit),
        "--grid", str(grid),
        "--json",
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=SOLVER_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"切阀求解超过 {SOLVER_TIMEOUT:.0f} 秒超时")
    except OSError as exc:
        raise RuntimeError(f"无法启动求解器：{exc}")

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-800:]
        raise RuntimeError(f"C++ 切阀求解器退出码 {proc.returncode}：{detail}")

    try:
        result = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"求解器输出不是有效 JSON：{exc}; 输出片段：{proc.stdout[:200]!r}")

    if not result.get("ok"):
        # 求解器内部“无法判定”等情况：只把错误透传给页面，不产出任何结果
        raise RuntimeError(f"切阀求解器返回失败：{result.get('error', '未知错误')}")
    return result


@app.route("/")
def index():
    return render_template("index.html", samples=SAMPLES, valve_samples=VALVE_SAMPLES)


@app.route("/api/meta", methods=["GET"])
def api_meta():
    return jsonify(
        {
            "ok": True,
            "limits": {
                "offset": {"min": OFFSET_MIN, "max": OFFSET_MAX},
                "flow": {"min": FLOW_MIN, "max": FLOW_MAX},
                "grid": list(GRID_CHOICES),
            },
            "valve_limits": {
                "flow": {"min": FLOW_MIN, "max": FLOW_MAX},
                "limit": {"min": VALVE_LIMIT_MIN, "max": VALVE_LIMIT_MAX},
                "grid": list(VALVE_GRID_CHOICES),
                "tick_dt": VALVE_TICK_DT,
            },
            "physics": {
                "outer_radius": 1.0,
                "inner_radius": 0.4,
                "viscosity": 1.0,
            },
            "samples": SAMPLES,
            "valve_samples": VALVE_SAMPLES,
            "solver_bin": SOLVER_BIN,
        }
    )


@app.route("/api/valve", methods=["POST"])
def api_valve():
    payload = request.get_json(silent=True)
    return valve_http_response(payload)


def valve_http_response(payload):
    """切阀模块的校验 + 调用 + 错误映射（/api/valve 与 /api/solve 兼容分发共用）。"""
    try:
        flow, limit, grid = validate_valve_payload(payload)
    except ValueError as exc:
        # 越界/格式错误：只报错，不产生求解结果
        return _error(str(exc), 400)

    try:
        result = run_valve_solver(flow, limit, grid)
    except FileNotFoundError as exc:
        app.logger.error("solver missing: %s", exc)
        return _error(str(exc), 500)
    except (RuntimeError, subprocess.SubprocessError) as exc:
        app.logger.error("valve solver failed: %s", exc)
        return _error(str(exc), 502)

    return jsonify(result)


@app.route("/api/solve", methods=["POST"])
def api_solve():
    payload = request.get_json(silent=True)

    # 兼容入口：切阀载荷（带 limit 字段，或显式 mode/kind/module=valve）
    # 直接分发到切阀模块；稳态载荷不含这些字段，行为与原契约完全一致。
    if isinstance(payload, dict) and (
        "limit" in payload
        or payload.get("mode") == "valve"
        or payload.get("kind") == "valve"
        or payload.get("module") == "valve"
    ):
        return valve_http_response(payload)

    try:
        offset, flow, grid = validate_payload(payload)
    except ValueError as exc:
        # 越界/格式错误：只报错，不产生求解结果
        return _error(str(exc), 400)

    try:
        result = run_solver(offset, flow, grid)
    except FileNotFoundError as exc:
        app.logger.error("solver missing: %s", exc)
        return _error(str(exc), 500)
    except (RuntimeError, subprocess.SubprocessError) as exc:
        app.logger.error("solver failed: %s", exc)
        return _error(str(exc), 502)

    return jsonify(result)


@app.route("/api/samples", methods=["GET"])
def api_samples():
    return jsonify({"ok": True, "samples": SAMPLES, "valve_samples": VALVE_SAMPLES})


if __name__ == "__main__":
    # 容器内由 Dockerfile CMD 启动；本地调试同样可用
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), threaded=True)
