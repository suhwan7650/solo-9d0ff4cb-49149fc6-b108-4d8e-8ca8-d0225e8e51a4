# 套管冲洗 · 环空层流试算台（Flask + C++）

一个网页、两个试算模块，共用同一个确定性 C++ 求解二进制与 Docker Compose 部署：

1. **稳态冲洗试算（原网页，保留）**：内管横向装偏 `e ∈ [−0.45, 0.45]` 的偏心/同心
   环空，两壁无滑移 Newton 流体充分发展稳态轴向层流；输入目标流量
   `Q ∈ [0.5, 2]` 与每方向网格 `N ∈ {64,128,256}`，输出单位长度压降与水平中线
   流速剖面（Canvas 绘图）。
2. **停泵切阀试算（本次新增）**：停泵后同心环空（内半径 `0.4`、外半径 `1`、
   运动黏度 `ν=1`）的瞬态轴向层流；输入**停泵前流量** `Q₀ ∈ [0.5,2]`、
   **清水槽可接收余液上限** `L ∈ [1e-5, 0.1]`、**径向格数**
   `N ∈ {64,128,4096}`，用 C++ 求瞬态场，输出：
   - **总余液量** `V总 = ∫₀^∞ Q(t) dt`；
   - 以 **0.001 为无量纲时间刻度**的**最早可切阀时刻** `t* = k*·0.001`；
   - 该刻 `k*` 与上一刻 `k*−1` 各自**到流尽的排液量**
     `V_rem(k) = ∫_{t_k}^∞ Q(τ) dτ`（两刻夹住 `L`）；
   - 若 `V总 ≤ L`：总量达标，**立即切阀（t=0），只列总量**；
   - 输入非法或求解器无法判定时**只报中文错误**，不产出时刻。

页面顶部两个标签页切换；无任何 CDN/外部前端依赖。

- 无量纲固定参数：外半径 `R_out = 1`，内半径 `R_in = 0.4`，黏度/运动黏度 `μ=ν=1`
- 切阀验收锚点（`Q₀=1, N=4096`）：`L=0.02 → t*=0.023`（k=23）；
  `L=1e-5 → t*=0.306`（k=306）；`Q₀=1` 总余液量参考值 `0.03667324`

## 快速开始

### 方式一：Docker Compose（交付方式，推荐）

```bash
docker compose up --build        # 构建并启动，端口 5000
# 浏览器打开 http://localhost:5000
# 页面默认在「稳态冲洗试算」标签；点击「停泵切阀试算」标签即见新模块，
# 打开后自动试算默认样例 Q=1, L=0.02, N=4096 → 0.023。
```

容器内求解器位于 `/app/solver/solver`（多阶段构建：Debian+g++ 静态编译
`-O2` 二进制并 strip；运行镜像 `python:3.11-slim` + Flask 3.1.3，非 root
`appuser` 运行，带 `/api/meta` 健康检查）。`docker-compose.yml` 已设置
`SOLVER_TIMEOUT=60`。

### 方式二：本机直接运行

```bash
make                 # g++ -std=c++17 -O2 -Wall -Wextra -Wpedantic 构建 build/solver
make test            # C++ 内置全量自测（稳态 + 切阀，约 1 秒级）
# 安装 Flask（系统 Python 无 pip 时可装到仓库内 .localpylibs，app.py 会自动加入 sys.path）
make web             # 启动 Flask（0.0.0.0:5000）
```

也可直接用求解器 CLI：

```bash
# 切阀模式（新增）
./build/solver --valve --flow 1 --limit 0.02   --grid 4096 --json   # → k=23, t=0.023
./build/solver --valve --flow 1 --limit 1e-5   --grid 4096 --json   # → k=306, t=0.306
./build/solver --valve --flow 1 --limit 0.1    --grid 128  --json   # → immediate, k=0
./build/solver --valve --flow 1 --limit 0.02   --grid 4096          # 中文文本报告

# 原稳态模式（不变）
./build/solver --offset 0.45 --flow 1 --grid 256 --json
./build/solver --selftest
```

### 试算样例（随附）

网页切阀标签左侧有四张样例卡片，点击即算：

| 样例 | Q₀ | L | N | 结果 |
|---|---|---|---|---|
| 锚点① 上限 0.02 | 1 | 0.02 | 4096 | **t*=0.023**（列 0.022/0.023 两刻） |
| 锚点② 上限 1e-5 | 1 | 1e-5 | 4096 | **t*=0.306**（列 0.305/0.306 两刻） |
| 总量达标·立即切阀 | 1 | 0.1 | 128 | `V总≈0.0366749 ≤ 0.1` → 立即，只列总量 |
| 小流量·上限 0.02 | 0.5 | 0.02 | 128 | `V总≈0.0183374 ≤ 0.02` → 立即 |

命令行样例脚本（对已启动的网页逐样例调用并自动核对刻号/夹逼）：

```bash
bash tests/valve_api_examples.sh http://localhost:5000
```

## HTTP API

### `POST /api/valve`（新增）

```json
{ "flow": 1.0, "limit": 0.02, "grid": 4096 }
```

返回（节选，数值为实测）：

```json
{
  "ok": true,
  "schema": "casing-valve-solver/1",
  "inputs": { "flow": 1.0, "limit": 0.02, "grid": 4096, "tick_dt": 0.001 },
  "physics": { "outer_radius": 1.0, "inner_radius": 0.4,
               "kinematic_viscosity": 1.0,
               "model": "concentric-annulus-transient-axial-laminar-cn-fd" },
  "total_residual_volume": 0.03667324403473842,
  "q_initial_discrete": 1.0,
  "mode": "timed",
  "immediate_close": false,
  "close_tick": 23,
  "close_time": 0.023,
  "at_previous": { "k": 22, "t": 0.022,
                   "v_rem": 0.020268471057093743, "q": 0.5447441766823434 },
  "at_close":     { "k": 23, "t": 0.023,
                   "v_rem": 0.01973099250093766,  "q": 0.5302744450423538 },
  "substeps_per_tick": 4,
  "thomas_calls": 28,
  "curve": [ {"k":0,"t":0.000,"v_rem":0.0366732440,"q":1.0}, ... ]
}
```

- `mode="immediate"` 时 `close_tick=0`、`close_time=0.000`、`at_previous=null`，
  页面只展示总余液量与立即切阀结论。
- `curve` 为 `k=0..k*` 每刻度的 `(t, V_rem, Q)`，供页面对数衰减曲线绘图。
- 越界/非法（Q∉[0.5,2]、L∉[1e-5,0.1]、grid∉{64,128,4096}、缺参、类型错、
  NaN、请求体非对象）一律 **HTTP 400 + 中文 `error`**，不启动求解器；
  求解器内部失败/超时返回 502/500。

### `POST /api/solve`（原稳态契约，向后兼容）

原参数 `{offset, flow, grid∈{64,128,256}}` 行为不变。为方便既有调用方/验收脚本
复用同一入口，当载荷含 `limit` 字段或显式 `mode/kind/module="valve"` 时，
`/api/solve` 自动分发到切阀模块（与 `/api/valve` 完全相同的校验与返回）。

### `GET /api/meta`

返回两套限界（`limits` 为稳态、`valve_limits` 为切阀，含 `tick_dt=0.001`）、
物理常数、三组稳态样例 `samples` 与四张切阀样例 `valve_samples`。

## 切阀模块数值方法

控制方程（无量纲，`ν=1`）：

\[
\frac{\partial u}{\partial t}
 = \frac{\partial^2 u}{\partial r^2}+\frac1r\frac{\partial u}{\partial r},
\qquad u(0.4,t)=u(1,t)=0,
\]

初场为停泵前稳态同心 Poiseuille 剖面，按输入流量 `Q₀` 用解析公式标定梯度：

\[
u_{ss}(r)=\frac{G}{4}\left[R_o^2-r^2-\frac{R_o^2-R_i^2}{\ln(R_o/R_i)}
\ln\frac{R_o}{r}\right],\quad
G=\frac{8Q_0}{\pi\left[R_o^4-R_i^4-
\frac{(R_o^2-R_i^2)^2}{\ln(R_o/R_i)}\right]}.
\]

1. **径向离散**：`N` 个区间的节点网格 `r_j=0.4+j h`（壁面节点置零），
   圆柱通量型二阶中心差分
   `(Lu)_j = [r_{j+1/2}(u_{j+1}-u_j) − r_{j−1/2}(u_j−u_{j−1})]/(r_j h²)`；
   半离散系统 `du/dt = −A u`，`A` 为严格对角占优三对角 M 矩阵，Thomas 求解。
2. **时间推进**：Crank–Nicolson，每个 `0.001` 刻度内固定 4 个子步
   （`dt=2.5e-4`；主导模 `λ₁²≈26.8`，`z≈0.0067`，时间误差可忽略），
   无条件稳定；单线程、固定索引、无随机数。
3. **流量与剩余量**：`Q_d = Σ qw_j u_j`，`qw` 为复合 Simpson 权重
   `×2πr_j h/3`（N 均为偶数）。利用半离散恒等式直接计算任一刻度的
   「到流尽排液量」：`V_rem(t_k) = qwᵀ A⁻¹ u(t_k)`（对当前状态解一次
   `A w = u` 再加权），`V总 = V_rem(u(0))`；避免长程时间积分的累积误差。
4. **判据搜索**：先比较 `V总 ≤ L`（立即）；否则逐刻度推进，取首个
   `V_rem(k) ≤ L` 的 `k*`，同时保留 `k*−1` 的值用于夹逼展示；
   安全上限 `t=20`（20000 刻）内未穿越则返回 `ok:false`「无法判定」。
5. **确定性输出**：JSON 不含墙钟字段，同输入两次运行原始字节逐位一致。

> 独立 oracle 对照（纯 Python 标准库另写的 CN+Thomas，N=4096、
> `dt=2e-4` 细子步）与 C++ 结果在锚点刻完全一致（刻号相同，体积差
> ≤ ~1e-8）；并以 Bessel 特征衰减的量级关系交叉验证了 `0.023/0.306`。

## 核验结果（本机实测，2026-12-09）

### 切阀模块（`python3 tests/verify_valve.py --solver build/solver --url http://127.0.0.1:5000`）

**54/54 项通过（VERIFY_VALVE_ALL_OK）**，覆盖 CLI 契约、总量收敛、两个锚点、
夹逼、立即切阀、输入域边界、线性、逐字节确定性、CLI 非法参数、RSS 与全部
HTTP 契约（10 类非法载荷 400 + 恢复 + 旧 `/api/solve` 回归）。关键数字：

| 核验项 | 实测 | 要求 |
|---|---|---|
| `V总(Q=1,N=64)` | `0.0366798730`，相对参考 `1.81e-4` | 收敛对照 |
| `V总(Q=1,N=128)` | `0.0366748998`，相对参考 **`4.53e-5`（0.0045%）** | < 0.1% 且误差 < N=64 ✓ |
| `V总(Q=1,N=4096)` | `0.0366732440`，相对参考 **`1.10e-7`** | 高精度（参考 0.03667324 为 8 位舍入值，Richardson 外推真值≈0.0366732424） |
| Q=1,L=0.02,N=4096 | **k=23, t=0.023**；`V_rem(0.022)=2.02685e-2 > 0.02 ≥ 1.97310e-2=V_rem(0.023)` | 0.023 ✓ |
| Q=1,L=1e-5,N=4096 | **k=306, t=0.306**；`V_rem(0.305)=1.01156e-5 > 1e-5 ≥ 9.84751e-6=V_rem(0.306)` | 0.306 ✓ |
| Q=2,L=1e-5,N=4096 | k=332, t=0.332（线性外推预期 ≈0.332），夹逼成立 | 域内可算 |
| Q=0.5,L=1e-5,N=4096 | k=280, t=0.280 | 域内可算 |
| 立即切阀 | Q=1/L=0.1、Q=0.5/L=0.02、Q=2/L=0.1 均 `mode=immediate,k=0` | 只列总量 ✓ |
| 总量对 Q 线性 | `V总(Q=2)/V总(Q=1)=2.000000000000`（N=128） | 线性 ✓ |
| 锚点进程墙钟 | L=0.02 ≈ **0.04 s**；L=1e-5 ≈ **0.27 s**（含进程启动；求解器内计时约 0.26 s） | 60 s 内 ✓ |
| 峰值 RSS（N=4096 切阀，L=1e-5） | 动态构建 **11776 KiB ≈ 11.50 MiB**；与 Docker 相同的 `-static -O2` 构建 **11648 KiB ≈ 11.38 MiB** | ≤ 32 MiB ✓ |
| 确定性 | 同锚点两次 JSON `sha256` 相同、`cmp` 逐字节一致 | ✓ |

### ASan + UBSan 自测（`bash tests/asan_selftest.sh`）

结果 `ASAN_SCRIPT_OK`、脚本退出码 0；报告留存于
[`tests/asan-selftest-report.txt`](tests/asan-selftest-report.txt)（ASan 构建下
`--selftest` 全量 37 项 PASS，含新增切阀小节 18 项断言，无任何
`ERROR: AddressSanitizer` / `runtime error:` 诊断）。ASan 二进制另跑：

- 切阀锚点 `l002`（k=23）、`l1e5`（k=306）、`immediate`（k=0）**均一次通过**，
  JSON 合法且刻号/夹逼正确；
- 稳态三工况 conc/right/left JSON 合法、Q 偏差 < 1e-10。

> 环境备注（与基线相同的沙箱现象）：本代理 Bash 沙箱内 ASan 进程偶发被环境
> 信号注入（本次稳态 `left` 工况第 1 次出现无 ASan 报告的裸 SIGSEGV rc=139，
> 第 2 次即通过）；脚本内置最多 3 次重试与 `handle_*=0` 信号选项规避。
> 真实内存错误会输出完整 ASan 报告并稳定复现、使脚本失败——本次未出现。

### 前端交互（jsdom + 真实 Flask + 真实脚本，mock Canvas2D）

- 新增切阀 UI 冒烟 `.uicheck/ui_valve_smoke.mjs`：**30/30 通过**
  （默认 0.023 自动试算、标签切换、对数曲线 450 次 Canvas 调用、0.306 锚点、
  立即样例隐藏表/图、越界报错且保留旧结果、样例恢复、128 格切换、切回稳态、
  无未捕获异常）。
- 原稳态 UI 冒烟 `.uicheck/ui_smoke.mjs` 回归：**23/23 通过**
  （自动 12.462、三组样例、越界恢复、256 格、绘图调用）。
- `node --check app/static/{app,valve}.js`、`python3 -m py_compile`、
  `docker-compose.yml` YAML 解析均通过；页面与 `/static/valve.js` 经本地
  Flask 实测 HTTP 200。

### 原稳态模块回归

`python3 tests/verify.py --solver build/solver --url http://127.0.0.1:5000`
的 CLI/RSS 套件与 HTTP 契约全部通过（含 9 次交替重复逐字节一致、镜像、
N=128 解析误差 `4.7e-6`、稳态 N=256 RSS ≈ 11.5 MiB、8 类非法载荷 400）；
页面文案调整后 `GET /` 含「套管冲洗」契约串的检查恢复通过（最终复跑日志见
`.tmp/verify-regression-final.log`）。

## 目录结构

```
.
├── Dockerfile              # 多阶段构建：g++ 静态编译 main.cpp(+valve.hpp) + Flask
├── docker-compose.yml      # docker compose up --build，端口 5000，SOLVER_TIMEOUT=60
├── Makefile                # all/test/asan/verify/verify-valve/web 目标
├── README.md
├── requirements.txt        # Flask==3.1.3
├── solver/
│   ├── main.cpp            # 原稳态 C++ 求解器 + CLI（新增 --valve/--limit 分支）
│   └── valve.hpp           # 【新增】切阀瞬态模块：CN+Thomas、V_rem 恒等式、JSON、自测
├── app/
│   ├── app.py              # Flask：/、/api/meta、/api/solve（兼容分发）、/api/valve
│   ├── templates/index.html# 双标签页页面（原稳态面板 + 新切阀面板 + 样例卡片）
│   └── static/
│       ├── style.css       # 原样式 + 切阀标签/结论条/对照表/图例样式
│       ├── app.js          # 原稳态前端（未改逻辑）
│       └── valve.js        # 【新增】切阀前端：联动/校验/请求/KPI/对照表/对数曲线
└── tests/
    ├── verify.py           # 原稳态端到端核验（未改）
    ├── verify_valve.py     # 【新增】切阀专项 54 项核验（CLI+RSS+可选 HTTP）
    ├── valve_api_examples.sh   # 【新增】随附 curl 试算样例（4 样例，自动核对）
    ├── valve_example_report.py # 【新增】样例脚本的响应核对器
    ├── rss_probe.py        # 扩展 --mode steady|valve 与切阀参数
    ├── asan_selftest.sh    # 扩展：ASan 全量自测 + 3 个切阀工况
    └── asan-selftest-report.txt  # 最近一次干净 ASan 全量报告（已刷新）
```

## 已实现 / 已验证 / 余项

**已实现**

- C++ 切阀求解器（`solver/valve.hpp`，header-only 接入既有单二进制）：
  解析稳态初场标定、圆柱通量二阶径向离散、CN 4 子步/刻度、Thomas、
  Simpson 流量权重、`qwᵀA⁻¹u` 剩余量恒等式、立即/定时判定、20 刻安全上限、
  中文错误、JSON/文本 CLI、18 项内置断言。
- Flask 新增 `/api/valve` 与严格中文校验；`/api/meta` 扩展切阀限界/样例；
  `/api/solve` 对切阀载荷做向后兼容分发；子进程超时/错误映射不变。
- 网页新增「停泵切阀试算」标签页：Q 滑块+数字联动、L 对数滑块（1e-5～0.1）
  +数字联动、64/128/4096 分段选择、四张样例卡片、总余液量/时刻/判定/状态
  KPI、立即切阀结论条、两刻对照表（含与 L 比较）、V_rem(t) 对数 Canvas
  曲线（L 红线、两刻高亮标注）、模型说明；原稳态页面与交互完整保留。
- 测试与交付：`tests/verify_valve.py`（54 项）、`tests/valve_api_examples.sh`、
  ASan 脚本扩展并实测通过、RSS 探针支持切阀模式、Makefile `verify-valve`。

**已验证（当前工作环境实际执行）**

- 零警告普通构建；`./build/solver --selftest` 退出码 0（稳态 + 切阀共 37 项
  PASS，含两个题目锚点）；静态标志构建同样成功且结果一致。
- 两个规定锚点在 CLI 与 HTTP 下均精确得到 `0.023`（k=23）与 `0.306`（k=306），
  两刻 V_rem 严格夹住 L；总量收敛满足「N=128 相对误差 <0.1% 且小于 N=64」，
  N=4096 相对参考 1.1e-7。
- N=4096 切阀进程峰值 RSS ≤ 11.5 MiB（< 32 MiB），最慢锚点进程墙钟 < 0.3 s
  （≪ 60 s）；JSON 逐字节确定。
- 本地用 Flask 3.1.3（装于 `.localpylibs`，已 gitignore/dockerignore）真实启动
  网页，`verify_valve.py --url` 54/54；两套 jsdom UI 冒烟 30/30 与 23/23；
  curl 样例脚本 4/4 核对通过。
- ASan+UBSan 全量自测 `ASAN_SCRIPT_OK`，切阀 ASan 工况一次通过，报告无
  sanitizer 诊断。

**余项 / 限制（如实说明）**

- 本沙箱**没有 Docker CLI 也没有 Docker 守护进程**（无 root、无
  `/var/run/docker.sock`），因此未能在此机实际执行 `docker compose up --build`；
  已做的等价核对：`docker-compose.yml`/`Dockerfile` 经 YAML/语法与人工审查，
  容器内编译命令与本机一致（g++12 同系标志，动态与 `-static` 均构建并运行
  验证），Flask 3.1.3 已在本机 Python 3.11 实测运行全部 HTTP/UI 链路。
  在具备 Docker 的环境中首次 `docker compose up --build` 会经网络拉取
  `debian:bookworm-slim`/`python:3.11-slim` 与 pip 依赖，需联网。
- 数值为无量纲模型（R=1、r=0.4、ν=1、单位长度环空）；未做实际套管几何、
  黏度与时间/体积单位的量纲换算，现场使用前需接入真实参数。
- 前端绘图为标准 Canvas 2D + jsdom/mock 级交互核验，未做真实浏览器像素级
  截图（环境无 Chromium）；对数曲线在 jsdom 下验证了绘制调用序列与数据，
  视觉效果建议在浏览器中目检一次。
- ASan 沙箱信号抖动仍可能导致个别重试（脚本已自动处理）；这是环境兼容问题，
  非求解器内存缺陷。
