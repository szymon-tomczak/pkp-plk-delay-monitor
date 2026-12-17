(() => {
  "use strict";

  const STATS_URL = "./stats.json";
  const SUPPORTED_SCHEMA_VERSION = 1;
  const STALE_DATA_THRESHOLD_HOURS = 30;
  const STALE_DATA_THRESHOLD_MS = STALE_DATA_THRESHOLD_HOURS * 60 * 60 * 1000;
  const SVG_NS = "http://www.w3.org/2000/svg";

  const state = {
    doc: null,
    routes: [],
    selectedRouteKey: null,
    problemOnly: false,
    chartMetric: "punctuality",
    customNote: "",
  };

  const $ = (id) => document.getElementById(id);
  const els = {
    topBanner: $("top-banner"),
    modeBadge: $("mode-badge"),
    modeNote: $("mode-note"),
    updatedAt: $("updated-at"),
    operatingDate: $("operating-date"),
    reloadBtn: $("reload-btn"),
    staleBanner: $("stale-banner"),
    errorBanner: $("error-banner"),
    kpiBreakdown: $("kpi-breakdown"),
    kpiPunctuality: $("kpi-punctuality"),
    kpiPunctualitySub: $("kpi-punctuality-sub"),
    kpiMeanDelay: $("kpi-mean-delay"),
    kpiMeanDelaySub: $("kpi-mean-delay-sub"),
    kpiMaxDelay: $("kpi-max-delay"),
    kpiMaxDelaySub: $("kpi-max-delay-sub"),
    kpiRuns: $("kpi-runs-cancelled"),
    kpiRunsSub: $("kpi-runs-cancelled-sub"),
    trendSub: $("trend-sub"),
    trendSelect: $("trend-metric-select"),
    trendChart: $("trend-chart"),
    trendNote: $("trend-note"),
    methodList: $("method-list"),
    methodNotes: $("method-notes"),
    routesCount: $("routes-count"),
    routesList: $("routes-list"),
    problemOnly: $("routes-problem-only"),
    receiptRouteSelect: $("receipt-route-select"),
    receiptNoteInput: $("receipt-note-input"),
    receiptCanvas: $("receipt-canvas"),
    downloadReceiptBtn: $("download-receipt-btn"),
    receiptStatus: $("receipt-status"),
    schemaInfo: $("schema-info"),
  };

  /* ---------- Safe value helpers (all text goes through textContent / canvas) ---------- */

  function safeText(value, fallback = "—") {
    if (value === null || value === undefined) {
      return fallback;
    }
    const text = String(value).replace(/[\u0000-\u001F\u007F]/g, " ").trim();
    return text.length > 0 ? text : fallback;
  }

  function numOrNull(value) {
    if (value === null || value === undefined || typeof value === "boolean") {
      return null;
    }
    const num = Number(value);
    return Number.isFinite(num) ? num : null;
  }

  function intOr(value, fallback = 0) {
    const num = numOrNull(value);
    return num === null ? fallback : Math.max(0, Math.trunc(num));
  }

  function fmt(value, digits, unit = "") {
    const num = numOrNull(value);
    return num === null ? "—" : `${num.toFixed(digits)}${unit}`;
  }

  function formatTimestamp(isoUtc) {
    const raw = safeText(isoUtc, "");
    if (!raw) {
      return "brak danych";
    }
    const date = new Date(raw);
    if (Number.isNaN(date.getTime())) {
      return raw;
    }
    try {
      const warsaw = new Intl.DateTimeFormat("pl-PL", {
        timeZone: "Europe/Warsaw",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(date);
      return `${warsaw} (${date.toISOString().slice(11, 16)} UTC)`;
    } catch {
      return date.toISOString();
    }
  }

  function validateDoc(doc) {
    if (!doc || typeof doc !== "object" || Array.isArray(doc)) {
      return "nieprawidłowy format stats.json";
    }
    if (doc.schema_version !== SUPPORTED_SCHEMA_VERSION) {
      return `nieobsługiwana wersja schematu (${safeText(doc.schema_version)}); oczekiwano ${SUPPORTED_SCHEMA_VERSION}`;
    }
    if (typeof doc.demo_mode !== "boolean") {
      return "brak pola demo_mode (true/false) — nie można ustalić trybu DEMO / LIVE";
    }
    if (!doc.summary || typeof doc.summary !== "object") {
      return "brak sekcji summary";
    }
    if (!Array.isArray(doc.routes) || !Array.isArray(doc.history)) {
      return "brak sekcji routes lub history";
    }
    return null;
  }

  /* ---------- Route classification ---------- */

  function classifyRoute(route) {
    const courses = intOr(route.unique_courses);
    const delayed = intOr(route.delayed_courses);
    const cancelled = intOr(route.cancelled_courses);
    const maxDelay = numOrNull(route.max_delay_minutes) ?? 0;
    if (courses === 0) {
      return { label: "BRAK DANYCH", tone: "muted", severity: 0 };
    }
    if (cancelled > 0) {
      return { label: "ODWOŁANY", tone: "bad", severity: 3 };
    }
    if (delayed > 0) {
      return { label: "OPÓŹNIONY", tone: maxDelay >= 15 ? "bad" : "warn", severity: 2 };
    }
    return { label: "W NORMIE", tone: "good", severity: 1 };
  }

  function sortRoutes(routes) {
    return routes
      .map((route) => ({ route, status: classifyRoute(route) }))
      .sort((a, b) => {
        if (b.status.severity !== a.status.severity) {
          return b.status.severity - a.status.severity;
        }
        const maxA = numOrNull(a.route.max_delay_minutes) ?? -1;
        const maxB = numOrNull(b.route.max_delay_minutes) ?? -1;
        if (maxB !== maxA) {
          return maxB - maxA;
        }
        return safeText(a.route.route_key).localeCompare(safeText(b.route.route_key));
      });
  }

  /* ---------- Error handling ---------- */

  function showError(message) {
    els.staleBanner.textContent = "";
    els.staleBanner.hidden = true;
    els.errorBanner.textContent = message;
    els.errorBanner.hidden = false;
    if (els.topBanner) {
      els.topBanner.dataset.mode = "error";
    }
    els.modeBadge.className = "badge badge--error";
    els.modeBadge.textContent = "BŁĄD DANYCH";
    els.modeNote.textContent = "";
    els.downloadReceiptBtn.disabled = true;
  }

  function clearError() {
    els.errorBanner.textContent = "";
    els.errorBanner.hidden = true;
  }

  function renderStaleWarning(doc) {
    const raw = safeText(doc.generated_at_utc, "");
    const generatedMs = raw ? Date.parse(raw) : Number.NaN;
    if (!Number.isFinite(generatedMs)) {
      els.staleBanner.textContent =
        "Uwaga: dane są nieaktualne lub brak poprawnego znacznika czasu (generated_at_utc).";
      els.staleBanner.hidden = false;
      return;
    }

    const ageMs = Date.now() - generatedMs;
    if (ageMs > STALE_DATA_THRESHOLD_MS) {
      const ageHours = Math.floor(ageMs / (60 * 60 * 1000));
      els.staleBanner.textContent =
        `Uwaga: dane są nieaktualne — ostatnia aktualizacja była ${ageHours} godz. temu ` +
        `(ponad ${STALE_DATA_THRESHOLD_HOURS} godz., wygenerowano: ${formatTimestamp(raw)}).`;
      els.staleBanner.hidden = false;
      return;
    }

    els.staleBanner.textContent = "";
    els.staleBanner.hidden = true;
  }

  /* ---------- Top bar + KPI + methodology ---------- */

  function renderTopBar(doc) {
    const isDemo = doc.demo_mode === true;
    if (els.topBanner) {
      els.topBanner.dataset.mode = isDemo ? "demo" : "live";
    }
    els.modeBadge.className = isDemo ? "badge badge--demo" : "badge badge--live";
    els.modeBadge.textContent = isDemo ? "TRYB DEMO" : "TRYB LIVE";
    els.modeNote.textContent = isDemo
      ? "Dane demonstracyjne (nie z żywego API)."
      : "Dane z lokalnej bazy (monitorowane stacje).";
    els.updatedAt.textContent = formatTimestamp(doc.generated_at_utc);
    els.updatedAt.title = safeText(doc.generated_at_utc);
    els.operatingDate.textContent = safeText(doc.operating_date);
    els.schemaInfo.textContent = `schema v${safeText(doc.schema_version)}`;
  }

  function renderKpis(doc) {
    const s = doc.summary;
    const m = doc.methodology || {};
    const threshold = intOr(m.on_time_threshold_minutes, 5);
    const unique = intOr(s.unique_courses);
    const punctual = intOr(s.punctual_courses);
    const delayed = intOr(s.delayed_courses);
    const cancelled = intOr(s.cancelled_courses);
    const snapshots = intOr(s.total_snapshots);
    const pct = numOrNull(s.punctuality_percent);
    const maxDelay = numOrNull(s.max_delay_minutes);

    els.kpiBreakdown.textContent =
      `Punktualne: ${punctual} · Opóźnione: ${delayed} · Odwołane: ${cancelled}`;

    els.kpiPunctuality.textContent = fmt(pct, 1, "%");
    els.kpiPunctuality.className = "kpi-card__value " + (
      pct === null ? "tone-muted" : pct >= 80 ? "tone-good" : pct >= 50 ? "tone-warn" : "tone-bad"
    );
    els.kpiPunctualitySub.textContent = unique === 0
      ? "brak kursów w bazie dla tej daty"
      : `${punctual} z ${unique} unikalnych kursów (≤ ${threshold} min)`;

    els.kpiMeanDelay.textContent = fmt(s.mean_delay_minutes, 1, " min");
    els.kpiMeanDelay.className = "kpi-card__value " +
      (numOrNull(s.mean_delay_minutes) === null ? "tone-muted" : "tone-warn");
    els.kpiMeanDelaySub.textContent = "kursy nieodwołane, ostatni zapis kursu";

    els.kpiMaxDelay.textContent = maxDelay === null ? "—" : `${Math.trunc(maxDelay)} min`;
    els.kpiMaxDelay.className = "kpi-card__value " +
      (maxDelay === null ? "tone-muted" : maxDelay >= 15 ? "tone-bad" : "");
    els.kpiMaxDelaySub.textContent = "największe opóźnienie kursu w dniu";

    els.kpiRuns.textContent = `${unique} / ${cancelled}`;
    els.kpiRuns.className = "kpi-card__value " + (cancelled > 0 ? "tone-bad" : "");
    els.kpiRunsSub.textContent = `unikalne kursy / odwołane · zapisów w bazie: ${snapshots}`;
  }

  function renderMethodology(doc) {
    const m = doc.methodology || {};
    const rows = [
      ["Próg punktualności", `${intOr(m.on_time_threshold_minutes, 5)} min`],
      ["Monitorowane stacje", String(intOr(m.monitored_stations))],
      ["Obserwowane trasy", String(intOr(m.monitored_routes))],
      ["Jednostka liczenia", safeText(m.counting_unit)],
      ["Podstawa opóźnienia", safeText(m.delay_basis)],
      ["Okno historii", `${intOr(m.history_window_days)} dni`],
    ];
    const dl = document.createDocumentFragment();
    for (const [label, value] of rows) {
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = value;
      dl.append(dt, dd);
    }
    els.methodList.replaceChildren(dl);

    const notes = Array.isArray(m.notes) ? m.notes : [];
    const ul = document.createDocumentFragment();
    for (const note of notes) {
      const li = document.createElement("li");
      li.textContent = safeText(note);
      ul.appendChild(li);
    }
    els.methodNotes.replaceChildren(ul);
  }

  /* ---------- Trend chart (inline SVG built with createElementNS) ---------- */

  const METRICS = {
    punctuality: { key: "punctuality_percent", unit: "%", digits: 1, fixedMax: 100 },
    mean: { key: "mean_delay_minutes", unit: " min", digits: 1, fixedMax: null },
    max: { key: "max_delay_minutes", unit: " min", digits: 0, fixedMax: null },
  };

  function svgEl(name, attrs = {}) {
    const node = document.createElementNS(SVG_NS, name);
    for (const [key, value] of Object.entries(attrs)) {
      node.setAttribute(key, String(value));
    }
    return node;
  }

  function dayNumber(isoDate) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate);
    if (!m) {
      return null;
    }
    return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) / 86400000;
  }

  function renderChart() {
    const doc = state.doc;
    const metric = METRICS[state.chartMetric] || METRICS.punctuality;
    const points = [];
    for (const entry of doc.history) {
      const date = safeText(entry && entry.date, "");
      const day = dayNumber(date);
      if (day === null) {
        continue;
      }
      points.push({
        date,
        day,
        value: numOrNull(entry[metric.key]),
        courses: intOr(entry.unique_courses),
      });
    }
    points.sort((a, b) => a.day - b.day);

    const windowDays = intOr((doc.methodology || {}).history_window_days, 14);
    els.trendSub.textContent = `Ostatnie ${windowDays} dni (tylko dni obecne w bazie)`;

    if (points.length === 0) {
      const empty = document.createElement("div");
      empty.className = "chart-empty";
      empty.textContent = "Brak historii w bazie — wykres pojawi się po zebraniu danych.";
      els.trendChart.replaceChildren(empty);
      els.trendNote.textContent = "";
      return;
    }

    const W = 720;
    const H = 280;
    const pad = { l: 52, r: 24, t: 18, b: 44 };
    const plotW = W - pad.l - pad.r;
    const plotH = H - pad.t - pad.b;

    const values = points.map((p) => p.value).filter((v) => v !== null);
    const topValue = metric.fixedMax ?? Math.max(5, Math.ceil(Math.max(0, ...values) / 5) * 5);
    const firstDay = points[0].day;
    const span = points[points.length - 1].day - firstDay;

    const xOf = (p) => (span === 0 ? pad.l + plotW / 2 : pad.l + ((p.day - firstDay) / span) * plotW);
    const yOf = (v) => pad.t + plotH - (v / topValue) * plotH;

    const svg = svgEl("svg", {
      viewBox: `0 0 ${W} ${H}`,
      role: "img",
      "aria-label": "Wykres trendu z ostatnich dni",
    });

    for (let i = 0; i <= 4; i += 1) {
      const value = (topValue * i) / 4;
      const y = yOf(value);
      svg.appendChild(svgEl("line", { class: "chart__grid", x1: pad.l, x2: W - pad.r, y1: y, y2: y }));
      const label = svgEl("text", { class: "chart__label", x: pad.l - 8, y: y + 4, "text-anchor": "end" });
      label.textContent = `${Number.isInteger(value) ? value : value.toFixed(1)}`;
      svg.appendChild(label);
    }

    // Line segments are broken where a day has no value (no interpolation across gaps).
    let path = "";
    let open = false;
    for (const p of points) {
      if (p.value === null) {
        open = false;
        continue;
      }
      path += `${open ? "L" : "M"}${xOf(p).toFixed(1)} ${yOf(p.value).toFixed(1)} `;
      open = true;
    }
    if (path) {
      svg.appendChild(svgEl("path", { class: "chart__line", d: path.trim() }));
    }

    const labelEvery = Math.max(1, Math.ceil(points.length / 7));
    points.forEach((p, index) => {
      const x = xOf(p);
      if (index % labelEvery === 0 || index === points.length - 1) {
        const label = svgEl("text", { class: "chart__label", x, y: H - pad.b + 20, "text-anchor": "middle" });
        label.textContent = p.date.slice(5);
        svg.appendChild(label);
      }
      if (p.value !== null) {
        const dot = svgEl("circle", { class: "chart__point", cx: x, cy: yOf(p.value), r: 4 });
        const title = svgEl("title");
        title.textContent = `${p.date}: ${p.value.toFixed(metric.digits)}${metric.unit} (kursów: ${p.courses})`;
        dot.appendChild(title);
        svg.appendChild(dot);
      }
    });

    els.trendChart.replaceChildren(svg);
    els.trendNote.textContent = points.length === 1
      ? "W bazie jest dopiero 1 dzień — trend pojawi się po kolejnych dniach."
      : `Dni z danymi: ${points.length}. Dni bez zapisów w bazie nie są rysowane ani uzupełniane.`;
  }

  /* ---------- Routes list ---------- */

  function renderRoutes() {
    const all = state.routes;
    const visible = state.problemOnly
      ? all.filter((item) => item.status.severity >= 2)
      : all;
    els.routesCount.textContent = `${visible.length} / ${all.length} tras`;

    if (visible.length === 0) {
      const li = document.createElement("li");
      li.className = "routes-empty";
      li.textContent = all.length === 0
        ? "Brak obserwowanych tras w bazie."
        : "Brak opóźnionych lub odwołanych tras dla tej daty operacyjnej.";
      els.routesList.replaceChildren(li);
      return;
    }

    const scale = Math.max(
      15,
      ...visible.map((item) => numOrNull(item.route.max_delay_minutes) ?? 0)
    );
    const fragment = document.createDocumentFragment();

    for (const { route, status } of visible) {
      const key = safeText(route.route_key, "");
      const courses = intOr(route.unique_courses);
      const maxDelay = numOrNull(route.max_delay_minutes);

      const li = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      const isSelected = key === state.selectedRouteKey;
      button.className = "route-item" + (isSelected ? " route-item--selected" : "");
      button.setAttribute("aria-pressed", isSelected ? "true" : "false");

      const top = document.createElement("div");
      top.className = "route-item__top";
      const idGroup = document.createElement("span");
      idGroup.className = "route-item__id";
      const train = document.createElement("span");
      train.className = "route-item__train";
      train.textContent = safeText(route.train_number);
      const code = document.createElement("span");
      code.className = "route-item__code";
      code.textContent = safeText(route.route_key);
      idGroup.append(train, code);
      const tag = document.createElement("span");
      tag.className = `status-tag status-tag--${status.tone}`;
      tag.textContent = status.label;
      top.append(idGroup, tag);

      const station = document.createElement("p");
      station.className = "route-item__station";
      station.textContent = `Stacja / odcinek: ${safeText(route.station_name)}`;

      const track = document.createElement("div");
      track.className = "route-item__bar-track";
      const fill = document.createElement("div");
      fill.className = `route-item__bar-fill route-item__bar-fill--${status.tone}`;
      const widthPct = courses === 0
        ? 0
        : status.severity === 3 && (maxDelay ?? 0) === 0
          ? 100
          : Math.min(100, Math.max((maxDelay ?? 0) > 0 ? 8 : 3, Math.round(((maxDelay ?? 0) / scale) * 100)));
      fill.style.width = `${widthPct}%`;
      track.appendChild(fill);

      const metrics = document.createElement("div");
      metrics.className = "route-item__metrics";
      const left = document.createElement("span");
      left.textContent = courses === 0
        ? "Brak zapisów dla tej daty"
        : maxDelay === null
          ? "Brak kursów nieodwołanych (brak opóźnienia do policzenia)"
          : `Maks: +${fmt(maxDelay, 0)} min · Śr: ${fmt(route.mean_delay_minutes, 1)} min`;
      const right = document.createElement("span");
      right.textContent = `Kursy: ${courses} (zapisów: ${intOr(route.total_snapshots)}) · ` +
        `Opóźn.: ${intOr(route.delayed_courses)} · Odwoł.: ${intOr(route.cancelled_courses)}`;
      metrics.append(left, right);

      button.append(top, station, track, metrics);
      button.addEventListener("click", () => {
        state.selectedRouteKey = key;
        els.receiptRouteSelect.value = key;
        renderRoutes();
        renderReceipt();
      });

      li.appendChild(button);
      fragment.appendChild(li);
    }
    els.routesList.replaceChildren(fragment);
  }

  function populateReceiptSelect() {
    const fragment = document.createDocumentFragment();
    for (const { route, status } of state.routes) {
      const opt = document.createElement("option");
      opt.value = safeText(route.route_key, "");
      opt.textContent =
        `${safeText(route.train_number)} — ${safeText(route.station_name)} (${status.label})`;
      fragment.appendChild(opt);
    }
    els.receiptRouteSelect.replaceChildren(fragment);

    const keys = state.routes.map((item) => safeText(item.route.route_key, ""));
    if (!keys.includes(state.selectedRouteKey)) {
      state.selectedRouteKey = keys.length > 0 ? keys[0] : null;
    }
    if (state.selectedRouteKey !== null) {
      els.receiptRouteSelect.value = state.selectedRouteKey;
    }
  }

  /* ---------- Receipt (canvas -> PNG) ---------- */

  function selectedRouteItem() {
    return state.routes.find((item) => safeText(item.route.route_key, "") === state.selectedRouteKey) || null;
  }

  function wrapLines(ctx, text, maxWidth) {
    const words = safeText(text, "").split(/\s+/);
    const lines = [];
    let current = "";
    for (const word of words) {
      const next = current ? `${current} ${word}` : word;
      if (ctx.measureText(next).width <= maxWidth) {
        current = next;
      } else {
        if (current) {
          lines.push(current);
        }
        current = word;
      }
    }
    if (current) {
      lines.push(current);
    }
    return lines.length > 0 ? lines : ["—"];
  }

  function drawRow(ctx, left, right, y, bold = false) {
    ctx.font = `${bold ? "700 " : ""}20px ui-monospace, Consolas, monospace`;
    ctx.fillStyle = "#111827";
    ctx.textAlign = "left";
    ctx.fillText(left, 40, y);
    ctx.textAlign = "right";
    ctx.fillText(right, 600, y);
    ctx.textAlign = "left";
  }

  function drawDivider(ctx, y) {
    ctx.strokeStyle = "#94a3b8";
    ctx.lineWidth = 2;
    ctx.setLineDash([7, 6]);
    ctx.beginPath();
    ctx.moveTo(40, y);
    ctx.lineTo(600, y);
    ctx.stroke();
    ctx.setLineDash([]);
  }

  function drawBarcode(ctx, seedText, startY) {
    let hash = 2166136261;
    for (let i = 0; i < seedText.length; i += 1) {
      hash ^= seedText.charCodeAt(i);
      hash = Math.imul(hash, 16777619);
    }
    let x = 70;
    ctx.fillStyle = "#0f172a";
    while (x < 570) {
      hash ^= hash << 13;
      hash ^= hash >>> 17;
      hash ^= hash << 5;
      const barW = (Math.abs(hash) % 4) + 2;
      const gapW = (Math.abs(hash >> 3) % 4) + 2;
      if (x + barW <= 570) {
        ctx.fillRect(x, startY, barW, 54);
      }
      x += barW + gapW;
    }
  }

  function renderReceipt() {
    const doc = state.doc;
    const canvas = els.receiptCanvas;
    const ctx = canvas.getContext("2d");
    if (!doc || !ctx) {
      return;
    }
    const item = selectedRouteItem();
    const route = item ? item.route : null;
    const status = item ? item.status : { label: "BRAK TRAS", tone: "muted", severity: 0 };
    const isDemo = doc.demo_mode === true;

    ctx.fillStyle = "#faf8f2";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.strokeStyle = "#cbd5e1";
    ctx.lineWidth = 3;
    ctx.strokeRect(12, 12, canvas.width - 24, canvas.height - 24);

    ctx.textAlign = "center";
    ctx.fillStyle = "#0f172a";
    ctx.font = "700 28px ui-monospace, Consolas, monospace";
    ctx.fillText("PARAGON ZA OPÓŹNIENIE", 320, 68);
    ctx.font = "600 18px ui-monospace, Consolas, monospace";
    ctx.fillStyle = "#475569";
    ctx.fillText("PKP PLK DELAY MONITOR", 320, 98);
    ctx.fillStyle = isDemo ? "#b45309" : "#15803d";
    ctx.font = "700 17px ui-monospace, Consolas, monospace";
    ctx.fillText(`TRYB: ${isDemo ? "DEMO" : "LIVE"}  |  DATA: ${safeText(doc.operating_date)}`, 320, 130);
    ctx.textAlign = "left";
    drawDivider(ctx, 152);

    let y = 190;
    let lostLabel = "—";
    let lostRed = false;
    if (route) {
      drawRow(ctx, "POCIĄG", safeText(route.train_number), y, true);
      y += 34;
      drawRow(ctx, "KOD TRASY", safeText(route.route_key), y);
      y += 34;
      ctx.font = "20px ui-monospace, Consolas, monospace";
      ctx.fillStyle = "#111827";
      ctx.fillText("STACJA / ODCINEK:", 40, y);
      y += 28;
      ctx.font = "700 20px ui-monospace, Consolas, monospace";
      for (const line of wrapLines(ctx, safeText(route.station_name), 560).slice(0, 2)) {
        ctx.fillText(line, 40, y);
        y += 28;
      }
      y += 8;
      drawDivider(ctx, y);
      y += 38;

      const courses = intOr(route.unique_courses);
      const maxDelay = numOrNull(route.max_delay_minutes);
      const cancelled = intOr(route.cancelled_courses);
      drawRow(ctx, "STATUS", status.label, y, true);
      y += 34;
      drawRow(ctx, "UNIKALNE KURSY", String(courses), y);
      y += 34;
      drawRow(ctx, "MAKS. OPÓŹNIENIE", maxDelay === null ? "—" : `+${Math.trunc(maxDelay)} min`, y, true);
      y += 34;
      drawRow(ctx, "ŚREDNIE OPÓŹNIENIE", fmt(route.mean_delay_minutes, 1, " min"), y);
      y += 34;
      drawRow(ctx, "ODWOŁANE KURSY", String(cancelled), y);
      y += 34;

      if (courses === 0) {
        lostLabel = "BRAK DANYCH";
      } else if (cancelled > 0) {
        lostLabel = "ODWOŁANY";
        lostRed = true;
      } else {
        lostLabel = `${Math.trunc(maxDelay ?? 0)} MIN`;
        lostRed = (maxDelay ?? 0) >= 15;
      }
    } else {
      drawRow(ctx, "ZAKRES", "BRAK TRAS", y, true);
      y += 38;
    }

    drawDivider(ctx, y);
    y += 38;
    const s = doc.summary;
    drawRow(ctx, "PUNKTUALNOŚĆ (MONITOR.)", fmt(s.punctuality_percent, 1, "%"), y);
    y += 32;
    drawRow(ctx, "KURSY / ODWOŁANIA", `${intOr(s.unique_courses)} / ${intOr(s.cancelled_courses)}`, y);
    y += 36;
    drawDivider(ctx, y);
    y += 46;

    ctx.fillStyle = "#0f172a";
    ctx.font = "700 22px ui-monospace, Consolas, monospace";
    ctx.fillText("STRACONY CZAS:", 40, y);
    ctx.textAlign = "right";
    ctx.fillStyle = lostRed ? "#b91c1c" : "#0f172a";
    ctx.font = "700 28px ui-monospace, Consolas, monospace";
    ctx.fillText(lostLabel, 600, y);
    ctx.textAlign = "left";

    y += 38;
    if (state.customNote) {
      ctx.fillStyle = "#334155";
      ctx.font = "italic 18px ui-monospace, Consolas, monospace";
      for (const line of wrapLines(ctx, `UWAGA: ${state.customNote}`, 560).slice(0, 2)) {
        ctx.fillText(line, 40, y);
        y += 24;
      }
    }

    drawDivider(ctx, 704);
    drawBarcode(ctx, `${safeText(doc.operating_date)}-${route ? safeText(route.route_key) : "ALL"}-${lostLabel}`, 726);

    ctx.textAlign = "center";
    ctx.fillStyle = "#475569";
    ctx.font = "15px ui-monospace, Consolas, monospace";
    ctx.fillText(`WYGENEROWANO: ${safeText(doc.generated_at_utc)}`, 320, 808);
    ctx.fillText(
      isDemo ? "DANE DEMO — NIE SĄ DANYMI Z ŻYWEGO API" : "DANE Z MONITOROWANYCH STACJI (NIE CAŁA SIEĆ)",
      320,
      832
    );
    ctx.fillText("NIEOFICJALNY PROJEKT PRYWATNY · NIE DOKUMENT", 320, 854);
    ctx.textAlign = "left";
    els.downloadReceiptBtn.disabled = false;
  }

  function downloadReceiptPng() {
    if (!state.doc) {
      return;
    }
    const item = selectedRouteItem();
    const slug = safeText(item ? item.route.route_key : "raport", "raport").replace(/[^A-Za-z0-9_-]/g, "_");
    const dateSlug = safeText(state.doc.operating_date, "").replace(/[^0-9-]/g, "") || "raport";
    const filename = `paragon-opoznienia-${slug}-${dateSlug}.png`;

    const trigger = (url, revoke) => {
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      if (revoke) {
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
      els.receiptStatus.textContent = `Zapisano: ${filename}`;
    };

    if (typeof els.receiptCanvas.toBlob === "function") {
      els.receiptCanvas.toBlob((blob) => {
        if (blob) {
          trigger(URL.createObjectURL(blob), true);
        } else {
          trigger(els.receiptCanvas.toDataURL("image/png"), false);
        }
      }, "image/png");
    } else {
      trigger(els.receiptCanvas.toDataURL("image/png"), false);
    }
  }

  /* ---------- Loading ---------- */

  async function loadStats() {
    clearError();
    els.reloadBtn.disabled = true;
    try {
      const response = await fetch(`${STATS_URL}?t=${Date.now()}`, { cache: "no-store" });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const doc = await response.json();
      const problem = validateDoc(doc);
      if (problem) {
        throw new Error(problem);
      }

      state.doc = doc;
      state.routes = sortRoutes(doc.routes);

      renderTopBar(doc);
      renderStaleWarning(doc);
      renderKpis(doc);
      renderMethodology(doc);
      renderChart();
      populateReceiptSelect();
      renderRoutes();
      renderReceipt();
    } catch (err) {
      const reason = err instanceof Error ? err.message : "nieznany błąd";
      showError(
        `Nie udało się wczytać stats.json (${reason}). ` +
        "Uruchom lokalny serwer HTTP w katalogu site_dist/ zamiast otwierać plik przez file://."
      );
    } finally {
      els.reloadBtn.disabled = false;
    }
  }

  els.reloadBtn.addEventListener("click", () => {
    void loadStats();
  });

  els.trendSelect.addEventListener("change", () => {
    state.chartMetric = els.trendSelect.value;
    if (state.doc) {
      renderChart();
    }
  });

  els.problemOnly.addEventListener("change", () => {
    state.problemOnly = els.problemOnly.checked;
    if (state.doc) {
      renderRoutes();
    }
  });

  els.receiptRouteSelect.addEventListener("change", () => {
    state.selectedRouteKey = els.receiptRouteSelect.value;
    if (state.doc) {
      renderRoutes();
      renderReceipt();
    }
  });

  els.receiptNoteInput.addEventListener("input", () => {
    state.customNote = safeText(els.receiptNoteInput.value, "");
    if (state.customNote === "—") {
      state.customNote = "";
    }
    if (state.doc) {
      renderReceipt();
    }
  });

  els.downloadReceiptBtn.addEventListener("click", downloadReceiptPng);

  void loadStats();
})();
