// =============================================================================
// 停泵后套管余流 · 同心环空瞬态轴向层流 · 切阀时刻试算（header-only）
//
// 物理模型（无量纲，运动黏度 ν = 1）：
//   同心环空  内半径 Ri = 0.4，外半径 Ro = 1.0；两壁无滑移 u(Ri,t)=u(Ro,t)=0。
//   停泵前：充分发展稳态轴向层流，其截面积分流量为 Q0（CLI 输入 flow ∈ [0.5,2]）。
//     稳态解析剖面（G = -dp/dz > 0，μ=ρν=1）：
//       u_ss(r) = G/4 * [ Ro² - r² - (Ro²-Ri²)/ln(Ro/Ri) * ln(Ro/r) ]
//       Q0      = π G/8 * [ Ro⁴ - Ri⁴ - (Ro²-Ri²)²/ln(Ro/Ri) ]
//   停泵后两端等压（轴向压力梯度为 0），流体仅靠黏性扩散衰减：
//       ∂u/∂t = ∂²u/∂r² + (1/r) ∂u/∂r,  r ∈ (Ri, Ro)
//
// 试算判据（时间刻度 Δt = 0.001）：
//   总余液量 V_tot = ∫_0^∞ Q(t) dt，Q(t)=2π∫_Ri^Ro r u(r,t) dr。
//   第 k 刻 t_k = kΔt “到流尽的排液量” V_rem(k) = ∫_{t_k}^∞ Q(τ) dτ。
//   清水槽可接收上限 L（limit ∈ [1e-5,0.1]）：
//     * 若 V_tot ≤ L：总量达标，k*=0 立即切阀，只报总量；
//     * 否则取最早 k≥1 使 V_rem(k) ≤ L，报 t_{k*}，并列 k* 与 k*-1 两刻的
//       V_rem（二者夹住 L：V_rem(k*-1) > L ≥ V_rem(k*)）。
//
// 数值方法（确定性、单线程、无随机数）：
//   * N 个径向区间（N ∈ {64,128,4096}）节点网格 r_j = Ri + j h，壁面节点置零；
//     圆柱通量型二阶中心差分（面半径 r_{j±1/2}），半离散为 du/dt = -A u，
//     A 为严格对角占优三对角 M 矩阵（Thomas 求解）。
//   * 时间推进 Crank-Nicolson，每个 0.001 刻度内分 SUBSTEPS=4 子步
//     （dt=2.5e-4；主导模 z=λ1²dt≈0.0067，时间误差可忽略）。
//   * 流量泛函 Q_d = Σ qw_j u_j，qw 为复合 Simpson 径向权重×2πr（N 为偶数）。
//   * 任意刻度的剩余排液量用半离散恒等式精确（对离散系统）计算：
//       V_rem(t_k) = qw^T A^{-1} u(t_k)
//     即对当前状态解一次 A w = u 再做权重内积；避免长程积分累积误差。
//   * V_tot = V_rem(u(0))。Q=1、N=4096 时 V_tot ≈ 0.036673244，
//     与参考值 0.03667324 相对差 ~1e-7；N=128 相对差 ~4.5e-5（<0.1%，优于 64）。
// =============================================================================

#ifndef CASING_VALVE_HPP
#define CASING_VALVE_HPP

#include <chrono>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>
#include <string>
#include <vector>

namespace valve {

constexpr double kPi = 3.14159265358979323846264338327950288;
constexpr double RO = 1.0;
constexpr double RI = 0.4;
constexpr double NU = 1.0;          // 运动黏度（无量纲）
constexpr double TICK = 0.001;      // 无量纲时间刻度
constexpr double FLOW_MIN = 0.5;
constexpr double FLOW_MAX = 2.0;
constexpr double LIMIT_MIN = 1.0e-5;
constexpr double LIMIT_MAX = 0.1;
constexpr int SUBSTEPS = 4;        // 每个刻度的 CN 子步数
constexpr int MAX_TICKS = 20000;   // 安全上限 t = 20（远超任何合法工况的穿越刻）

struct TickPoint {
    int k = 0;
    double t = 0.0;        // 刻度时间（k*TICK）
    double vRem = 0.0;     // 该刻到流尽的排液量 V_rem
    double q = 0.0;        // 该刻瞬时流量 Q(t)
};

struct ValveResult {
    bool ok = false;
    std::string error;

    double flow = 1.0;
    double limit = 1.0e-5;
    int grid = 0;

    double qInitial = 0.0;      // 初场离散 Simpson 积分流量（应≈flow）
    double totalVolume = 0.0;   // 总余液量 V_tot

    bool immediate = false;     // V_tot <= limit：立即切阀
    int closeK = -1;            // 最早可切阀刻度序号
    double closeTime = 0.0;     // closeK * TICK

    TickPoint atClose;           // 该刻（k*）
    TickPoint atPrevious;        // 上一刻（k*-1）
    std::vector<TickPoint> curve;// k=0..k* 的刻度曲线

    int thomasCalls = 0;
    long long elapsedUs = 0;
};

// ---------------------------------------------------------------------------
// 三对角 Thomas 求解（A 也用于 A^{-1} 剩余量恒等式）
// ---------------------------------------------------------------------------
inline bool thomasSolve(const std::vector<double> &low,
                        const std::vector<double> &diag,
                        const std::vector<double> &up,
                        const std::vector<double> &rhs,
                        std::vector<double> &x) {
    const int m = static_cast<int>(diag.size());
    if (m == 0 || static_cast<int>(low.size()) != m ||
        static_cast<int>(up.size()) != m || static_cast<int>(rhs.size()) != m) {
        return false;
    }
    std::vector<double> cp(m), dp(m);
    if (!std::isfinite(diag[0]) || diag[0] == 0.0) return false;
    cp[0] = up[0] / diag[0];
    dp[0] = rhs[0] / diag[0];
    for (int i = 1; i < m; ++i) {
        double den = diag[i] - low[i] * cp[i - 1];
        if (!std::isfinite(den) || den == 0.0) return false;
        if (i < m - 1) cp[i] = up[i] / den;
        dp[i] = (rhs[i] - low[i] * dp[i - 1]) / den;
    }
    x.assign(m, 0.0);
    x[m - 1] = dp[m - 1];
    for (int i = m - 2; i >= 0; --i) x[i] = dp[i] - cp[i] * x[i + 1];
    for (double v : x)
        if (!std::isfinite(v)) return false;
    return true;
}

inline bool validGrid(int n) { return n == 64 || n == 128 || n == 4096; }

// 刻度时间的干净序列化值：按 0.001 网格四舍五入到 3 位小数（避免 23*0.001 的
// 二进制尾差出现在 JSON 中），返回可直接嵌入 JSON 的数字字符串，如 "0.023"。
inline std::string gridTimeJson(int k) {
    std::ostringstream o;
    o << std::fixed << std::setprecision(3) << static_cast<double>(k) * TICK;
    return o.str();
}

inline std::string num17(double v) {
    std::ostringstream o;
    o << std::setprecision(17) << v;
    return o.str();
}

inline std::string jsonEscape(const std::string &s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        switch (c) {
            case '"':  out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (static_cast<unsigned char>(c) < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x",
                                  static_cast<unsigned char>(c));
                    out += buf;
                } else {
                    out.push_back(c);
                }
        }
    }
    return out;
}

inline std::string tickJson(const TickPoint &t) {
    std::ostringstream o;
    o << "{\"k\":" << t.k
      << ",\"t\":" << gridTimeJson(t.k)
      << ",\"v_rem\":" << num17(t.vRem)
      << ",\"q\":" << num17(t.q) << "}";
    return o.str();
}

// ---------------------------------------------------------------------------
// 主求解
// ---------------------------------------------------------------------------
inline ValveResult solveValve(double qTarget, double limit, int N) {
    ValveResult R;
    R.flow = qTarget;
    R.limit = limit;
    R.grid = N;

    if (!std::isfinite(qTarget) || qTarget < FLOW_MIN || qTarget > FLOW_MAX) {
        R.error = "停泵前流量必须在 [0.5, 2] 内";
        return R;
    }
    if (!std::isfinite(limit) || limit < LIMIT_MIN || limit > LIMIT_MAX) {
        R.error = "清水槽余液上限必须在 [1e-5, 0.1] 内";
        return R;
    }
    if (!validGrid(N)) {
        R.error = "径向格数只能是 64、128 或 4096";
        return R;
    }

    const auto tStart = std::chrono::steady_clock::now();

    const double h = (RO - RI) / static_cast<double>(N);
    std::vector<double> r(N + 1);
    for (int j = 0; j <= N; ++j) r[j] = RI + static_cast<double>(j) * h;

    // --- 停泵前稳态同心环空剖面（按目标流量 Q0 精确标定解析梯度 G） ---
    const double Llog = std::log(RO / RI);
    const double D2 = RO * RO - RI * RI;
    const double Kgeo = std::pow(RO, 4) - std::pow(RI, 4) - D2 * D2 / Llog;
    if (!(Kgeo > 0.0) || !std::isfinite(Kgeo)) {
        R.error = "环空几何常数异常";
        return R;
    }
    const double G = 8.0 * qTarget / (kPi * Kgeo);

    std::vector<double> u(N + 1, 0.0);
    for (int j = 0; j <= N; ++j) {
        u[j] = G / 4.0 *
               (RO * RO - r[j] * r[j] - D2 / Llog * std::log(RO / r[j]));
    }
    u[0] = 0.0;   // 内壁无滑移（解析式在 r=Ri 恰为 0，显式消除浮点残差）
    u[N] = 0.0;   // 外壁无滑移

    // --- Simpson 流量权重 qw[j] = 2π * (h/3) * w_j * r_j ---
    std::vector<double> sw(N + 1);
    for (int j = 0; j <= N; ++j) {
        if (j == 0 || j == N) sw[j] = 1.0;
        else if (j % 2 == 1) sw[j] = 4.0;
        else sw[j] = 2.0;
    }
    std::vector<double> qw(N + 1, 0.0);
    for (int j = 0; j <= N; ++j)
        qw[j] = 2.0 * kPi * (h / 3.0) * sw[j] * r[j];

    auto qOf = [&](const std::vector<double> &uu) -> double {
        double s = 0.0;
        for (int j = 0; j <= N; ++j) s += qw[j] * uu[j];
        return s;
    };

    // --- 半离散扩散矩阵 A=-L（未知量 j=1..N-1，M=N-1） ---
    const int M = N - 1;
    std::vector<double> Alow(M, 0.0), Adiag(M, 0.0), Aup(M, 0.0);
    for (int idx = 0; idx < M; ++idx) {
        const int j = idx + 1;
        const double rm = r[j] - 0.5 * h;   // r_{j-1/2}
        const double rp = r[j] + 0.5 * h;   // r_{j+1/2}
        Adiag[idx] = 2.0 / (h * h);         // (rp+rm)/(r_j h²) = 2/h²
        if (j >= 2) Alow[idx] = -rm / (r[j] * h * h);
        if (j <= N - 2) Aup[idx] = -rp / (r[j] * h * h);
    }

    // V_rem = qw^T A^{-1} u；失败返回 false
    auto remainingVolume = [&](const std::vector<double> &uu, double &vrem) -> bool {
        std::vector<double> rhs(M), w;
        for (int idx = 0; idx < M; ++idx) rhs[idx] = uu[idx + 1];
        ++R.thomasCalls;
        if (!thomasSolve(Alow, Adiag, Aup, rhs, w)) return false;
        double s = 0.0;
        for (int idx = 0; idx < M; ++idx) s += qw[idx + 1] * w[idx];
        if (!std::isfinite(s) || s < 0.0) return false;
        vrem = s;
        return true;
    };

    auto laplacian = [&](const std::vector<double> &uu, int j) -> double {
        const double rm = r[j] - 0.5 * h;
        const double rp = r[j] + 0.5 * h;
        return (rp * (uu[j + 1] - uu[j]) - rm * (uu[j] - uu[j - 1])) /
               (r[j] * h * h);
    };

    // 一个 Crank-Nicolson 子步：(I+dt/2 A) u^{n+1} = (I-dt/2 A) u^n
    auto cnStep = [&](std::vector<double> &uu, double dt) -> bool {
        std::vector<double> diagM(M), lowM(M), upM(M), rhs(M), x;
        const double half = 0.5 * dt;
        for (int idx = 0; idx < M; ++idx) {
            diagM[idx] = 1.0 + half * Adiag[idx];
            lowM[idx] = half * Alow[idx];
            upM[idx] = half * Aup[idx];
            rhs[idx] = uu[idx + 1] + half * laplacian(uu, idx + 1);
        }
        ++R.thomasCalls;
        if (!thomasSolve(lowM, diagM, upM, rhs, x)) return false;
        for (int idx = 0; idx < M; ++idx) uu[idx + 1] = x[idx];
        uu[0] = 0.0;
        uu[N] = 0.0;
        return true;
    };

    // --- k=0 初始刻 ---
    R.qInitial = qOf(u);
    double v0 = 0.0;
    if (!remainingVolume(u, v0)) {
        R.error = "初始剩余量（A^-1）求解失败";
        return R;
    }
    R.totalVolume = v0;
    R.curve.push_back(TickPoint{0, 0.0, v0, R.qInitial});

    // --- 总量达标：立即切阀，只列总量 ---
    if (v0 <= limit) {
        R.immediate = true;
        R.closeK = 0;
        R.closeTime = 0.0;
        R.atClose = R.curve[0];
        R.atPrevious = TickPoint{};
        R.ok = true;
        R.elapsedUs = std::chrono::duration_cast<std::chrono::microseconds>(
                           std::chrono::steady_clock::now() - tStart)
                           .count();
        return R;
    }

    // --- 逐刻度推进，找最早 V_rem(k) ≤ L ---
    const double dtSub = TICK / static_cast<double>(SUBSTEPS);
    for (int k = 1; k <= MAX_TICKS; ++k) {
        for (int s = 0; s < SUBSTEPS; ++s) {
            if (!cnStep(u, dtSub)) {
                R.error = "Crank-Nicolson 推进在 k=" + std::to_string(k) + " 失败";
                return R;
            }
        }
        double vk = 0.0;
        if (!remainingVolume(u, vk)) {
            R.error = "刻度 k=" + std::to_string(k) + " 剩余量求解失败";
            return R;
        }
        const double qk = qOf(u);
        if (!std::isfinite(qk)) {
            R.error = "刻度 k=" + std::to_string(k) + " 流量非有限";
            return R;
        }
        TickPoint tk{k, static_cast<double>(k) * TICK, vk, qk};
        R.curve.push_back(tk);

        if (vk <= limit) {
            R.immediate = false;
            R.closeK = k;
            R.closeTime = static_cast<double>(k) * TICK;
            R.atClose = tk;
            R.atPrevious = R.curve[k - 1];  // curve 下标恰为刻度 k
            R.ok = true;
            R.elapsedUs = std::chrono::duration_cast<std::chrono::microseconds>(
                               std::chrono::steady_clock::now() - tStart)
                               .count();
            return R;
        }
    }

    R.error = "在最大模拟时间 t=" + std::to_string(MAX_TICKS * TICK) +
              " 内余液量仍高于上限，无法判定最早切阀时刻";
    return R;
}

// ---------------------------------------------------------------------------
// JSON / 文本输出
// ---------------------------------------------------------------------------
inline std::string valveToJson(const ValveResult &R) {
    std::ostringstream o;
    o << "{\n";
    o << "  \"ok\": " << (R.ok ? "true" : "false") << ",\n";
    if (!R.ok) {
        o << "  \"error\": \"" << jsonEscape(R.error) << "\"\n";
        o << "}\n";
        return o.str();
    }
    o << "  \"schema\": \"casing-valve-solver/1\",\n";
    o << "  \"inputs\": {\"flow\":" << num17(R.flow)
      << ",\"limit\":" << num17(R.limit)
      << ",\"grid\":" << R.grid
      << ",\"tick_dt\":" << num17(TICK) << "},\n";
    o << "  \"physics\": {\"outer_radius\":" << num17(RO)
      << ",\"inner_radius\":" << num17(RI)
      << ",\"kinematic_viscosity\":" << num17(NU)
      << ",\"model\":\"concentric-annulus-transient-axial-laminar-cn-fd\"},\n";
    o << "  \"total_residual_volume\": " << num17(R.totalVolume) << ",\n";
    o << "  \"q_initial_discrete\": " << num17(R.qInitial) << ",\n";
    o << "  \"mode\": \"" << (R.immediate ? "immediate" : "timed") << "\",\n";
    o << "  \"immediate_close\": " << (R.immediate ? "true" : "false") << ",\n";
    o << "  \"close_tick\": " << R.closeK << ",\n";
    o << "  \"close_time\": " << gridTimeJson(R.closeK) << ",\n";
    o << "  \"at_close\": " << tickJson(R.atClose) << ",\n";
    if (R.immediate) {
        o << "  \"at_previous\": null,\n";
    } else {
        o << "  \"at_previous\": " << tickJson(R.atPrevious) << ",\n";
    }
    o << "  \"substeps_per_tick\": " << SUBSTEPS << ",\n";
    o << "  \"thomas_calls\": " << R.thomasCalls << ",\n";
    // 刻意不输出墙钟耗时：保证同输入 JSON 逐字节确定（耗时由调用方实测）
    o << "  \"curve\": [";
    for (size_t i = 0; i < R.curve.size(); ++i) {
        if (i) o << ",";
        o << tickJson(R.curve[i]);
    }
    o << "]\n";
    o << "}\n";
    return o.str();
}

inline std::string valveHuman(const ValveResult &R) {
    std::ostringstream o;
    o << "=== 停泵后同心环空余流 · 切阀试算 (C++ 求解器) ===\n";
    o << "停泵前流量 Q0 = " << R.flow
      << "  清水槽余液上限 L = " << R.limit
      << "  径向格 N = " << R.grid << "\n";
    o << "模型: 同心环空 r∈[0.4,1], ν=1, 两壁无滑移, 停泵后两端等压; "
         "CN 子步 " << SUBSTEPS << "/刻度, 刻度 Δt=0.001\n";
    o << std::fixed << std::setprecision(10);
    o << "总余液量 V_total = " << R.totalVolume
      << "  (初场离散 Q0 = " << R.qInitial << ")\n";
    if (R.immediate) {
        o << "判定: V_total ≤ L，总量达标 → 立即切阀（t=0）。\n";
    } else {
        o << std::setprecision(3);
        o << "最早可切阀时刻 t* = " << R.closeTime
          << " （第 " << R.closeK << " 个 0.001 刻度）\n";
        o << std::setprecision(10);
        o << "  上一刻 t=" << R.atPrevious.t
          << " (k=" << R.atPrevious.k << ") 到流尽排液量 V_rem = "
          << R.atPrevious.vRem << "  [Q=" << R.atPrevious.q << "]\n";
        o << "  该刻   t=" << R.atClose.t
          << " (k=" << R.atClose.k << ") 到流尽排液量 V_rem = "
          << R.atClose.vRem << "  [Q=" << R.atClose.q << "]\n";
        o << "  判据夹住: V_rem(prev) > L = " << R.limit
          << " ≥ V_rem(close)\n";
    }
    o << std::setprecision(3);
    o << "求解耗时 " << R.elapsedUs / 1000.0 << " ms; Thomas 调用 "
      << R.thomasCalls << " 次\n";
    return o.str();
}

// ---------------------------------------------------------------------------
// 内置自测（由 main 的 --selftest 汇总调用；返回失败项数）
// ---------------------------------------------------------------------------
inline int runValveSelftest() {
    int failures = 0;
    auto check = [&](bool cond, const std::string &msg) {
        std::cout << (cond ? "  [PASS] " : "  [FAIL] ") << msg << "\n";
        if (!cond) ++failures;
    };

    std::cout << "\n== valve transient selftest (停泵切阀) ==\n";
    const double VREF = 0.03667324;

    ValveResult v64 = solveValve(1.0, 1e-5, 64);
    ValveResult v128 = solveValve(1.0, 1e-5, 128);
    ValveResult v4096 = solveValve(1.0, 1e-5, 4096);
    if (!v64.ok || !v128.ok || !v4096.ok) {
        std::cout << "  [FAIL] grid solves: " << v64.error << " / "
                  << v128.error << " / " << v4096.error << "\n";
        return 99;
    }

    double e64 = std::fabs(v64.totalVolume - VREF) / VREF;
    double e128 = std::fabs(v128.totalVolume - VREF) / VREF;
    double e4096 = std::fabs(v4096.totalVolume - VREF) / VREF;
    std::cout << std::scientific << std::setprecision(4)
              << "  V_total N=64   = " << v64.totalVolume << "  relerr=" << e64 << "\n"
              << "  V_total N=128  = " << v128.totalVolume << "  relerr=" << e128 << "\n"
              << "  V_total N=4096 = " << v4096.totalVolume << "  relerr=" << e4096 << "\n";
    check(e128 < 1.0e-3, "Q=1 N=128 总余液量对参考 0.03667324 相对误差 < 0.1%");
    check(e128 < e64, "Q=1 N=128 总量误差小于 N=64（单调收敛）");
    check(e4096 < 1.0e-6, "Q=1 N=4096 总量相对参考误差 < 1e-6（实测约 1e-7）");
    check(std::fabs(v4096.totalVolume - VREF) < 2.0e-8,
          "Q=1 N=4096 总量与参考值绝对差 < 2e-8");

    // 锚点工况：Q=1, N=4096, L=0.02 → 0.023（k=23）
    ValveResult a = solveValve(1.0, 0.02, 4096);
    check(a.ok && !a.immediate && a.closeK == 23,
          "锚点 Q=1 L=0.02 N=4096 → 第 23 刻 t=0.023（实际 k=" +
              std::to_string(a.closeK) + "）");
    if (a.ok && !a.immediate) {
        check(a.atClose.k == 23 && std::fabs(a.atClose.t - 0.023) < 1e-12,
              "锚点 L=0.02 该刻时间 = 0.023");
        check(a.atClose.vRem <= 0.02 && a.atPrevious.vRem > 0.02,
              "锚点 L=0.02 两刻夹住上限：Vrem(0.022)>0.02≥Vrem(0.023)");
        std::cout << std::fixed << std::setprecision(10)
                  << "    Vrem(0.022)=" << a.atPrevious.vRem
                  << "  Vrem(0.023)=" << a.atClose.vRem << "\n";
    }

    // 锚点工况：Q=1, N=4096, L=1e-5 → 0.306（k=306）
    ValveResult b = solveValve(1.0, 1.0e-5, 4096);
    check(b.ok && !b.immediate && b.closeK == 306,
          "锚点 Q=1 L=1e-5 N=4096 → 第 306 刻 t=0.306（实际 k=" +
              std::to_string(b.closeK) + "）");
    if (b.ok && !b.immediate) {
        check(b.atClose.k == 306 && std::fabs(b.atClose.t - 0.306) < 1e-12,
              "锚点 L=1e-5 该刻时间 = 0.306");
        check(b.atClose.vRem <= 1.0e-5 && b.atPrevious.vRem > 1.0e-5,
              "锚点 L=1e-5 两刻夹住上限：Vrem(0.305)>1e-5≥Vrem(0.306)");
        std::cout << std::fixed << std::setprecision(12)
                  << "    Vrem(0.305)=" << b.atPrevious.vRem
                  << "  Vrem(0.306)=" << b.atClose.vRem << "\n";
    }

    // 总量达标立即切阀
    ValveResult imm = solveValve(1.0, 0.1, 4096);
    check(imm.ok && imm.immediate && imm.closeK == 0,
          "Q=1 L=0.1（Vtot≈0.0367<0.1）→ 立即切阀 k=0");
    ValveResult imm2 = solveValve(0.5, 0.02, 128);
    check(imm2.ok && imm2.immediate,
          "Q=0.5 L=0.02（Vtot≈0.0183<0.02）→ 立即切阀");
    ValveResult imm3 = solveValve(2.0, 0.1, 128);
    check(imm3.ok && imm3.immediate,
          "Q=2 L=0.1（Vtot≈0.0733<0.1）→ 立即切阀");

    // 线性：Vtot(Q) ∝ Q
    ValveResult q2 = solveValve(2.0, 1.0e-5, 128);
    if (v128.ok && q2.ok) {
        double linErr = std::fabs(q2.totalVolume - 2.0 * v128.totalVolume) /
                        q2.totalVolume;
        check(linErr < 1e-12, "总余液量对停泵前流量线性（Q=2 ≈ 2×Q=1，相对差 " +
                                  num17(linErr) + "）");
    }

    // 曲线 Q(t) 单调不增（初态为稳态剖面，模态系数均正）
    if (b.ok) {
        bool mono = true;
        for (size_t i = 1; i < b.curve.size(); ++i)
            if (b.curve[i].q > b.curve[i - 1].q * (1.0 + 1e-12)) mono = false;
        check(mono, "锚点 L=1e-5 曲线瞬时流量 Q(t) 单调衰减");
        check(b.elapsedUs < 5'000'000, "N=4096 锚点求解耗时 < 5 s（实测 " +
                                            std::to_string(b.elapsedUs / 1000) + " ms）");
    }

    // 确定性：同工况两次 JSON 逐字节一致
    std::string j1 = valveToJson(a);
    ValveResult a2 = solveValve(1.0, 0.02, 4096);
    std::string j2 = valveToJson(a2);
    check(a2.ok && j1 == j2, "同工况重复求解 JSON 逐字节一致（确定性）");

    // 非法输入只报错
    check(!solveValve(0.4, 0.02, 4096).ok, "Q=0.4 越界 → ok=false");
    check(!solveValve(2.1, 0.02, 4096).ok, "Q=2.1 越界 → ok=false");
    check(!solveValve(1.0, 0.0, 4096).ok, "L=0 越界 → ok=false");
    check(!solveValve(1.0, 0.2, 4096).ok, "L=0.2 越界 → ok=false");
    check(!solveValve(1.0, 0.02, 256).ok, "网格 256 非切阀档 → ok=false");
    check(!solveValve(std::numeric_limits<double>::quiet_NaN(), 0.02, 4096).ok,
          "NaN 流量 → ok=false");

    std::cout << (failures == 0 ? "VALVE_SELFTEST_OK\n"
                                : "VALVE_SELFTEST_FAILED\n");
    return failures;
}

}  // namespace valve

#endif  // CASING_VALVE_HPP
