/* 停泵切阀试算前端：模式标签、参数联动、调用 /api/valve、KPI/对照表/对数曲线 */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  // ---------------- DOM ----------------
  const tabs = Array.from(document.querySelectorAll(".mode-tab"));
  const panelSteady = $("panel-steady");
  const panelValve = $("panel-valve");

  const flowNumber = $("v-flow-number");
  const flowRange = $("v-flow-range");
  const limitNumber = $("v-limit-number");
  const limitRange = $("v-limit-range");
  const gridButtons = Array.from(document.querySelectorAll(".v-seg-btn"));
  const computeBtn = $("v-compute-btn");
  const errorBanner = $("v-error-banner");
  const sampleButtons = Array.from(document.querySelectorAll(".v-sample-btn"));

  const decisionBox = $("v-decision-box");
  const decisionIcon = $("v-decision-icon");
  const decisionTitle = $("v-decision-title");
  const decisionDesc = $("v-decision-desc");
  const bracketCard = $("v-bracket-card");
  const chartCard = $("v-chart-card");
  const curveCanvas = $("v-curve-chart");

  const LIMIT_MIN = 1e-5;
  const LIMIT_MAX = 0.1;
  const FLOW_MIN = 0.5;
  const FLOW_MAX = 2.0;
  let vGrid = 4096;
  let lastResult = null;
  let chartDrawPending = false;

  // ---------------- 格式化 ----------------
  function fmtVol(v) {
    if (!Number.isFinite(v)) return "—";
    if (v === 0) return "0";
    if (Math.abs(v) < 1e-3 || Math.abs(v) >= 10) return v.toExponential(4);
    return String(parseFloat(v.toPrecision(7)));
  }
  function fmtLimit(v) {
    if (!Number.isFinite(v)) return "—";
    if (v < 1e-3) return v.toExponential(0).replace("e-", "e−");
    return String(parseFloat(v.toPrecision(4)));
  }
  function fmtTime(t) {
    if (!Number.isFinite(t)) return "—";
    return Number(t).toFixed(3);
  }
  function showError(msg) {
    errorBanner.textContent = msg;
    errorBanner.hidden = false;
  }
  function clearError() {
    errorBanner.hidden = true;
    errorBanner.textContent = "";
  }
  function setLoading(loading) {
    computeBtn.disabled = loading;
    computeBtn.classList.toggle("is-loading", loading);
    computeBtn.querySelector(".btn-label").textContent = loading ? "切阀求解中…" : "开始切阀试算";
  }

  // ---------------- 模式标签 ----------------
  function switchMode(mode) {
    tabs.forEach((b) => {
      const on = b.dataset.mode === mode;
      b.classList.toggle("is-active", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    panelSteady.hidden = mode !== "steady";
    panelValve.hidden = mode !== "valve";
    if (mode === "valve" && lastResult) {
      requestAnimationFrame(() => drawCurve(lastResult));
    }
  }
  tabs.forEach((b) => b.addEventListener("click", () => switchMode(b.dataset.mode)));

  // ---------------- 控件联动 ----------------
  flowRange.addEventListener("input", () => {
    flowNumber.value = Number(flowRange.value).toFixed(2);
    flowNumber.classList.remove("invalid");
  });
  flowNumber.addEventListener("input", () => {
    const v = Number(flowNumber.value);
    if (Number.isFinite(v) && v >= FLOW_MIN && v <= FLOW_MAX) flowRange.value = String(v);
    flowNumber.classList.remove("invalid");
  });
  flowNumber.addEventListener("change", () => solve());
  flowRange.addEventListener("change", () => solve());

  function limitToSlider(L) {
    return Math.min(-1, Math.max(-5, Math.log10(L)));
  }
  function formatLimitInput(L) {
    if (L >= 1e-2) return String(parseFloat(L.toPrecision(4)));
    return String(parseFloat(L.toPrecision(3)));
  }
  limitRange.addEventListener("input", () => {
    const L = Math.pow(10, Number(limitRange.value));
    limitNumber.value = formatLimitInput(L);
    limitNumber.classList.remove("invalid");
  });
  limitNumber.addEventListener("input", () => {
    const v = Number(limitNumber.value);
    if (Number.isFinite(v) && v >= LIMIT_MIN && v <= LIMIT_MAX) {
      limitRange.value = String(limitToSlider(v).toFixed(3));
      limitNumber.classList.remove("invalid");
    }
  });
  limitNumber.addEventListener("change", () => solve());
  limitRange.addEventListener("change", () => solve());

  gridButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      vGrid = Number(btn.dataset.vgrid);
      gridButtons.forEach((b) => {
        const active = b === btn;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-checked", active ? "true" : "false");
      });
      solve();
    });
  });

  sampleButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const q = Number(btn.dataset.flow);
      const L = Number(btn.dataset.limit);
      vGrid = Number(btn.dataset.vgrid);
      flowNumber.value = String(q);
      flowRange.value = String(q);
      limitNumber.value = formatLimitInput(L);
      limitRange.value = limitToSlider(L).toFixed(3);
      gridButtons.forEach((b) => {
        const active = Number(b.dataset.vgrid) === vGrid;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-checked", active ? "true" : "false");
      });
      sampleButtons.forEach((b) => b.classList.toggle("is-active", b === btn));
      flowNumber.classList.remove("invalid");
      limitNumber.classList.remove("invalid");
      solve();
    });
  });

  computeBtn.addEventListener("click", () => solve());
  [flowNumber, limitNumber].forEach((inp) =>
    inp.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") solve();
    })
  );

  // ---------------- 收集与校验（与后端一致） ----------------
  function collectPayload() {
    const qRaw = flowNumber.value.trim();
    const lRaw = limitNumber.value.trim();
    const q = Number(qRaw);
    const L = Number(lRaw);
    if (qRaw === "" || !Number.isFinite(q)) {
      return { ok: false, error: "停泵前流量必须是数字（允许范围 0.5～2）。" };
    }
    if (lRaw === "" || !Number.isFinite(L)) {
      return { ok: false, error: "清水槽余液上限必须是数字（允许范围 1e-5～0.1）。" };
    }
    if (q < FLOW_MIN || q > FLOW_MAX) {
      flowNumber.classList.add("invalid");
      return { ok: false, error: `停泵前流量越界：${q} 不在 [0.5, 2] 内。越界不会求解；请改回合法值。` };
    }
    if (L < LIMIT_MIN || L > LIMIT_MAX) {
      limitNumber.classList.add("invalid");
      return {
        ok: false,
        error: `余液上限越界：${L} 不在 [1e-5, 0.1] 内。越界不会求解；请改回合法值。`,
      };
    }
    flowNumber.classList.remove("invalid");
    limitNumber.classList.remove("invalid");
    return { ok: true, payload: { flow: q, limit: L, grid: vGrid } };
  }

  // ---------------- 调用后端 ----------------
  async function solve() {
    const checked = collectPayload();
    if (!checked.ok) {
      showError(checked.error);
      return;
    }
    clearError();
    setLoading(true);
    try {
      const resp = await fetch("/api/valve", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(checked.payload),
      });
      let data = null;
      try { data = await resp.json(); } catch (_) { /* 非 JSON */ }
      if (!resp.ok || !data || data.ok === false) {
        showError((data && data.error) || `请求失败（HTTP ${resp.status}），请检查服务日志。`);
        return;
      }
      lastResult = data;
      render(data);
    } catch (err) {
      showError("无法连接试算服务：" + err.message + "。请确认已用 Docker Compose 启动网页（或 Flask 与 C++ 求解器正在运行）。");
    } finally {
      setLoading(false);
    }
  }

  // ---------------- 结果渲染 ----------------
  function render(r) {
    const L = r.inputs.limit;
    const immediate = r.immediate_close === true || r.mode === "immediate";

    $("v-kpi-total").textContent = fmtVol(r.total_residual_volume);
    $("v-kpi-total-sub").textContent =
      `Q₀=${r.inputs.flow} · N=${r.inputs.grid} · 参考 0.03667324（Q=1,N=4096）`;
    $("v-kpi-limit").textContent = `L = ${fmtLimit(L)}（范围 1e-5～0.1）`;
    $("v-kpi-grid").textContent = `${r.inputs.grid} 格`;
    $("v-kpi-solver").textContent =
      `CN ${r.substeps_per_tick} 子步/刻度 · Thomas ${r.thomas_calls} 次`;

    const decisionEl = $("v-kpi-decision");
    if (immediate) {
      $("v-kpi-time").textContent = "0（立即）";
      $("v-kpi-tick").textContent = "第 0 刻 · 总量达标";
      decisionEl.textContent = "立即切阀";
      decisionEl.style.color = "var(--wide)";
      decisionBox.className = "decision-box decision-ok";
      decisionIcon.textContent = "✓";
      decisionTitle.textContent = "总余液量达标，可立即切阀（t = 0）";
      decisionDesc.textContent =
        `总余液量 V总 = ${fmtVol(r.total_residual_volume)} ≤ 清水槽上限 L = ${fmtLimit(L)}，` +
        "无需等待；按规程立即切阀，本试算只列出总余液量。";
      bracketCard.hidden = true;
      chartCard.hidden = true;
    } else {
      const tClose = Number(r.close_time);
      $("v-kpi-time").textContent = fmtTime(tClose);
      $("v-kpi-tick").textContent = `第 ${r.close_tick} 个刻度 × Δt 0.001`;
      decisionEl.textContent = `${r.close_tick} 刻`;
      decisionEl.style.color = "var(--brand)";
      decisionBox.className = "decision-box decision-timed";
      decisionIcon.textContent = "⏱";
      decisionTitle.textContent =
        `最早可切阀时刻 t* = ${fmtTime(tClose)}（第 ${r.close_tick} 个 0.001 刻度）`;
      const vp = r.at_previous.v_rem;
      const vc = r.at_close.v_rem;
      decisionDesc.textContent =
        `上一刻 t=${fmtTime(r.at_previous.t)} 到流尽排液量 V_rem=${fmtVol(vp)} 仍高于 L=${fmtLimit(L)}；` +
        `到该刻 t=${fmtTime(r.at_close.t)} 降至 V_rem=${fmtVol(vc)} ≤ L，故最早在 ${fmtTime(tClose)} 切阀。`;

      // 对照表
      fillRow("prev", r.at_previous, L, false);
      fillRow("close", r.at_close, L, true);
      $("v-bracket-note").textContent =
        `判据夹住上限：V_rem(t=${fmtTime(r.at_previous.t)}) = ${fmtVol(vp)} > L = ${fmtLimit(L)} ≥ ` +
        `V_rem(t=${fmtTime(r.at_close.t)}) = ${fmtVol(vc)}。表中体积为无量纲模型值。`;
      bracketCard.hidden = false;
      chartCard.hidden = false;
      requestAnimationFrame(() => drawCurve(r));
    }
  }

  function fillRow(kind, tk, L, isClose) {
    $(`v-${kind}-t`).textContent = fmtTime(tk.t);
    $(`v-${kind}-k`).textContent = `k=${tk.k}`;
    $(`v-${kind}-v`).textContent = fmtVol(tk.v_rem);
    $(`v-${kind}-q`).textContent = fmtVol(tk.q);
    const cmp = $(`v-${kind}-cmp`);
    if (isClose) {
      cmp.textContent = `≤ L（${fmtLimit(L)}）· 可切阀`;
      cmp.className = "cmp-ok";
    } else {
      cmp.textContent = `> L（${fmtLimit(L)}）· 尚不能切`;
      cmp.className = "cmp-no";
    }
  }

  // ---------------- Canvas：V_rem(t) 对数曲线 ----------------
  function prepareCanvas(canvas) {
    const dpr = window.devicePixelRatio || 1;
    const rect = canvas.getBoundingClientRect();
    const w = Math.max(280, rect.width || canvas.clientWidth || 800);
    const h = Math.max(240, rect.height || 380);
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w, h };
  }

  const SUP = { "-": "⁻", "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹" };
  function supExp(e) {
    return String(e).split("").map((c) => SUP[c] || c).join("");
  }
  function logLabel(v) {
    const e = Math.round(Math.log10(v));
    return "10" + supExp(e);
  }
  function niceStep(raw) {
    if (raw <= 0 || !isFinite(raw)) return 1;
    const pow = Math.pow(10, Math.floor(Math.log10(raw)));
    const n = raw / pow;
    let f;
    if (n < 1.5) f = 1;
    else if (n < 3) f = 2;
    else if (n < 7) f = 5;
    else f = 10;
    return f * pow;
  }

  function drawCurve(r) {
    if (chartDrawPending) return;
    chartDrawPending = true;
    requestAnimationFrame(() => {
      chartDrawPending = false;
      drawCurveImpl(r);
    });
  }

  function drawCurveImpl(r) {
    const pts = r.curve || [];
    if (!pts.length) return;
    const { ctx, w, h } = prepareCanvas(curveCanvas);
    ctx.clearRect(0, 0, w, h);

    const M = { l: 78, r: 26, t: 22, b: 54 };
    const pw = w - M.l - M.r;
    const ph = h - M.t - M.b;
    const L = r.inputs.limit;
    const tClose = Number(r.close_time);
    const xMax = Math.max(tClose * 1.14, 0.01);

    let vHi = Math.max(r.total_residual_volume, L) * 1.22;
    let vLo = Math.min(L, r.at_close ? r.at_close.v_rem : L) * 0.55;
    if (!(vLo > 0) || !(vHi > vLo)) { vLo = 1e-6; vHi = 1; }
    const lLo = Math.log10(vLo), lHi = Math.log10(vHi);

    const X = (t) => M.l + (t / xMax) * pw;
    const Y = (v) => M.t + ph - ((Math.log10(Math.max(v, vLo * 0.999)) - lLo) / (lHi - lLo)) * ph;

    ctx.font = "12px system-ui, sans-serif";
    // 对数网格（每十倍程内 1/2/5 线，十倍程标刻度）
    const e0 = Math.floor(lLo) - 1;
    const e1 = Math.ceil(lHi) + 1;
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let e = e0; e <= e1; ++e) {
      for (const m of [1, 2, 5]) {
        const v = m * Math.pow(10, e);
        if (v < vLo * 0.98 || v > vHi * 1.02) continue;
        const y = Y(v);
        const decade = m === 1;
        ctx.strokeStyle = decade ? "#cbd5e1" : "#eef2f7";
        ctx.lineWidth = decade ? 1.2 : 1;
        ctx.beginPath(); ctx.moveTo(M.l, y); ctx.lineTo(w - M.r, y); ctx.stroke();
        if (decade) {
          ctx.fillStyle = "#64748b";
          ctx.fillText(logLabel(v), M.l - 8, y);
        }
      }
    }

    // x 刻度
    const xStep = niceStep(xMax / 6);
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    for (let t = 0; t <= xMax + 1e-12; t += xStep) {
      const x = X(t);
      ctx.strokeStyle = "#e2e8f0";
      ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x, M.t); ctx.lineTo(x, M.t + ph); ctx.stroke();
      ctx.fillStyle = "#64748b";
      ctx.fillText(t.toFixed(xStep < 0.01 ? 3 : xStep < 0.1 ? 2 : 1), x, M.t + ph + 8);
    }

    // 坐标轴
    ctx.strokeStyle = "#334155";
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.moveTo(M.l, M.t); ctx.lineTo(M.l, M.t + ph); ctx.lineTo(w - M.r, M.t + ph);
    ctx.stroke();

    // 轴标题
    ctx.fillStyle = "#334155";
    ctx.font = "13px system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    ctx.fillText("无量纲时间 t（刻度 Δt = 0.001）", M.l + pw / 2, h - 18);
    ctx.save();
    ctx.translate(18, M.t + ph / 2);
    ctx.rotate(-Math.PI / 2);
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("到流尽排液量 V_rem（对数刻度）", 0, 0);
    ctx.restore();

    // 上限 L 虚线
    const yL = Y(L);
    ctx.setLineDash([7, 5]);
    ctx.strokeStyle = "#dc2626";
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(M.l, yL); ctx.lineTo(w - M.r, yL); ctx.stroke();
    ctx.setLineDash([]);
    ctx.font = "bold 12.5px system-ui, sans-serif";
    ctx.textAlign = "left";
    ctx.textBaseline = "bottom";
    const lLabel = "槽容上限 L = " + fmtLimit(L);
    const lw = ctx.measureText(lLabel).width + 12;
    roundRectPath(ctx, w - M.r - lw - 6, yL - 24, lw, 20, 6);
    ctx.fillStyle = "rgba(255,255,255,.94)";
    ctx.fill();
    ctx.strokeStyle = "#fecaca";
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = "#b91c1c";
    ctx.fillText(lLabel, w - M.r - lw, yL - 10);

    // 曲线
    ctx.beginPath();
    pts.forEach((p, i) => {
      const x = X(p.t), y = Y(p.v_rem);
      if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = "#0e7490";
    ctx.lineWidth = 2.6;
    ctx.lineJoin = "round";
    ctx.lineCap = "round";
    ctx.stroke();

    // 每个刻度小点
    ctx.fillStyle = "#ffffff";
    ctx.strokeStyle = "#0e7490";
    ctx.lineWidth = 1.4;
    pts.forEach((p) => {
      ctx.beginPath();
      ctx.arc(X(p.t), Y(p.v_rem), 2.1, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
    });

    // 上一刻 / 该刻 高亮 + 标注
    const marks = [
      { tk: r.at_previous, color: "#ea580c", tag: "上一刻", dy: 16 },
      { tk: r.at_close, color: "#16a34a", tag: "可切阀刻", dy: -14 },
    ];
    marks.forEach(({ tk, color, tag, dy }) => {
      if (!tk) return;
      const x = X(tk.t), y = Y(tk.v_rem);
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = color + "66";
      ctx.lineWidth = 1.2;
      ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x, M.t + ph); ctx.stroke();
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.arc(x, y, 6, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.lineWidth = 1.8;
      ctx.strokeStyle = "#ffffff";
      ctx.stroke();

      const label = `${tag} t=${fmtTime(tk.t)}  V=${fmtVol(tk.v_rem)}`;
      ctx.font = "bold 12px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      const tw = ctx.measureText(label).width + 14;
      let lx = x;
      lx = Math.max(M.l + tw / 2 + 2, Math.min(w - M.r - tw / 2 - 2, lx));
      let ly = y + dy;
      ly = Math.max(M.t + 12, Math.min(M.t + ph - 12, ly));
      roundRectPath(ctx, lx - tw / 2, ly - 11, tw, 22, 7);
      ctx.fillStyle = "rgba(255,255,255,.95)";
      ctx.fill();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.2;
      ctx.stroke();
      ctx.fillStyle = color;
      ctx.fillText(label, lx, ly + 0.5);
    });
  }

  function roundRectPath(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  // 窗口尺寸变化重绘
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (lastResult && !panelValve.hidden) drawCurve(lastResult);
    }, 120);
  });

  // 首次自动试算：默认 Q=1、L=0.02、4096 格 → 应得 0.023 锚点
  solve();
})();
