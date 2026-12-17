(() => {
  "use strict";

  const STATS_URL = "./stats.json";
  const SUPPORTED_SCHEMA_VERSION = 1;
  const STALE_DATA_THRESHOLD_HOURS = 30;
  const STALE_DATA_THRESHOLD_MS = STALE_DATA_THRESHOLD_HOURS * 60 * 60 * 1000;
  const SVG_NS = "http://www.w3.org/2000/svg";
  const DEFAULT_MONITORED_SCOPE =
    "Monitorowany obszar: Małopolska, Podkarpacie (w tym kierunek Kraków–Krosno) " +
    "oraz węzeł Warszawa Zachodnia — wszyscy przewoźnicy: IC, REGIO, KMŁ i inni.";

  const state = {
    doc: null,
    items: [],
    selectedItemKey: null,
    problemOnly: false,
    stationFilter: "",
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
    monitoredScope: $("monitored-scope"),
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
    networkSection: $("network-stats-section"),
    networkDate: $("network-stats-date"),
    netTotal: $("net-total"),
    netInProgress: $("net-in-progress"),
    netCompleted: $("net-completed"),
    netNotStarted: $("net-not-started"),
    netCancelled: $("net-cancelled"),
    stationsSummary: $("stations-summary"),
    stationFilter: $("station-filter-select"),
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

  function fmtInt(value) {
    const num = numOrNull(value);
    if (num === null) {
      return "—";
    }
    try {
      return new Intl.NumberFormat("pl-PL").format(Math.trunc(num));
    } catch {
      return String(Math.trunc(num));
    }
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

  /* ---------- Normalization of train courses / route fallbacks ---------- */

  function classifyTrainCourse(train) {
    const delay = numOrNull(train.delay_minutes);
    if (train.is_cancelled === true || safeText(train.status, "") === "Cancelled") {
      return { label: "ODWOŁANY", tone: "bad", severity: 3 };
    }
    if (train.is_delayed === true) {
      return { label: "OPÓŹNIONY", tone: (delay ?? 0) >= 15 ? "bad" : "warn", severity: 2 };
    }
    return { label: "W NORMIE", tone: "good", severity: 1 };
  }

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

  const CARRIER_TONES = {
    IC: "ic",
    PR: "pr",
    "KMŁ": "kml",
    KML: "kml",
    KM: "reg",
    KS: "reg",
    "ŁKA": "reg",
    LKA: "reg",
    SKM: "reg",
  };
  const EMPTY_CARRIER_LABEL = "brak przewoźnika";

  function normalizeCarriersList(rawCarriers, fallbackCarrierCode) {
    const seen = new Set();
    const result = [];
    if (Array.isArray(rawCarriers)) {
      for (const entry of rawCarriers) {
        const code = safeText(entry, "");
        if (code && !seen.has(code)) {
          seen.add(code);
          result.push(code);
        }
      }
    }
    const fallback = safeText(fallbackCarrierCode, "");
    if (fallback && !seen.has(fallback)) {
      seen.add(fallback);
      result.push(fallback);
    }
    return result;
  }

  function createCarrierBadge(code) {
    const badge = document.createElement("span");
    const clean = safeText(code, "");
    if (!clean) {
      badge.className = "carrier-badge carrier-badge--empty";
      badge.textContent = EMPTY_CARRIER_LABEL;
      badge.title = "Brak informacji o przewoźniku w rekordzie";
      return badge;
    }
    const tone = CARRIER_TONES[clean.toUpperCase()] || "";
    badge.className = tone ? `carrier-badge carrier-badge--${tone}` : "carrier-badge";
    badge.textContent = clean;
    badge.title = `Przewoźnik: ${clean}`;
    return badge;
  }

  function createCarrierBadgesGroup(carriers) {
    const wrap = document.createElement("span");
    wrap.className = "carrier-badges";
    if (!Array.isArray(carriers) || carriers.length === 0) {
      wrap.appendChild(createCarrierBadge(""));
      return wrap;
    }
    for (const code of carriers) {
      wrap.appendChild(createCarrierBadge(code));
    }
    return wrap;
  }

  function buildDisplayItems(doc) {
    if (Array.isArray(doc.trains) && doc.trains.length > 0) {
      return doc.trains
        .map((train) => {
          const status = classifyTrainCourse(train);
          const carriers = normalizeCarriersList(train.carriers, train.carrier_code);
          return {
            kind: "train",
            key: safeText(train.course_id, safeText(train.route_key, "")),
            routeKey: safeText(train.route_key, ""),
            trainNumber: safeText(train.train_number),
            trainName: safeText(train.train_name, ""),
            carrierCode: carriers[0] || "",
            carriers,
            stationName: safeText(train.station_name),
            delayMinutes: numOrNull(train.delay_minutes),
            meanDelayMinutes: numOrNull(train.delay_minutes),
            uniqueCourses: 1,
            delayedCourses: status.severity === 2 ? 1 : 0,
            cancelledCourses: status.severity === 3 ? 1 : 0,
            snapshotsCount: intOr(train.snapshots_count, 1),
            status,
          };
        })
        .sort((a, b) => {
          if (b.status.severity !== a.status.severity) {
            return b.status.severity - a.status.severity;
          }
          const dA = a.delayMinutes ?? -1;
          const dB = b.delayMinutes ?? -1;
          if (dB !== dA) {
            return dB - dA;
          }
          return a.trainNumber.localeCompare(b.trainNumber, "pl");
        });
    }

    return doc.routes
      .map((route) => {
        const status = classifyRoute(route);
        const carriers = normalizeCarriersList(route.carriers, route.carrier_code);
        return {
          kind: "route",
          key: safeText(route.route_key, ""),
          routeKey: safeText(route.route_key, ""),
          trainNumber: safeText(route.train_number),
          trainName: "",
          carrierCode: carriers[0] || "",
          carriers,
          stationName: safeText(route.station_name),
          delayMinutes: numOrNull(route.max_delay_minutes),
          meanDelayMinutes: numOrNull(route.mean_delay_minutes),
          uniqueCourses: intOr(route.unique_courses),
          delayedCourses: intOr(route.delayed_courses),
          cancelledCourses: intOr(route.cancelled_courses),
          snapshotsCount: intOr(route.total_snapshots),
          status,
        };
      })
      .sort((a, b) => {
        if (b.status.severity !== a.status.severity) {
          return b.status.severity - a.status.severity;
        }
        const dA = a.delayMinutes ?? -1;
        const dB = b.delayMinutes ?? -1;
        if (dB !== dA) {
          return dB - dA;
        }
        return a.routeKey.localeCompare(b.routeKey, "pl");
      });
  }

  /* ---------- Error & stale handling ---------- */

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

  /* ---------- Top bar, KPI, network stats, methodology ---------- */

  function renderTopBar(doc) {
    const isDemo = doc.demo_mode === true;
    if (els.topBanner) {
      els.topBanner.dataset.mode = isDemo ? "demo" : "live";
    }
    els.modeBadge.className = isDemo ? "badge badge--demo" : "badge badge--live";
    els.modeBadge.textContent = isDemo ? "TRYB DEMO" : "TRYB LIVE";
    els.modeNote.textContent = isDemo
      ? "Dane demonstracyjne (nie z żywego API)."
      : "Dane z lokalnej bazy LIVE (wszyscy przewoźnicy na monitorowanych stacjach).";
    els.updatedAt.textContent = formatTimestamp(doc.generated_at_utc);
    els.updatedAt.title = safeText(doc.generated_at_utc);
    els.operatingDate.textContent = safeText(doc.operating_date);
    els.schemaInfo.textContent = `schema v${safeText(doc.schema_version)}`;

    const scopeText = safeText((doc.methodology || {}).monitored_scope, DEFAULT_MONITORED_SCOPE);
    if (els.monitoredScope) {
      els.monitoredScope.textContent = scopeText;
    }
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

  function renderNetworkStats(doc) {
    const net = doc.network_stats;
    if (!net || typeof net !== "object") {
      els.networkSection.hidden = true;
      return;
    }
    els.networkSection.hidden = false;
    els.networkDate.textContent = `Polska · ${safeText(net.operating_date, safeText(doc.operating_date))}`;
    els.netTotal.textContent = fmtInt(net.total_trains);
    els.netInProgress.textContent = fmtInt(net.in_progress_count);
    els.netCompleted.textContent = fmtInt(net.completed_count);
    els.netNotStarted.textContent = fmtInt(net.not_started_count);

    const cancelled = numOrNull(net.cancelled_count);
    const partial = numOrNull(net.partial_cancelled_count);
    if (cancelled === null) {
      els.netCancelled.textContent = "—";
    } else if (partial !== null && partial > 0) {
      els.netCancelled.textContent = `${fmtInt(cancelled)} (${fmtInt(partial)} częśc.)`;
    } else {
      els.netCancelled.textContent = fmtInt(cancelled);
    }
  }

  function renderMethodology(doc) {
    const m = doc.methodology || {};
    const rows = [
      ["Monitorowany obszar", safeText(m.monitored_scope, DEFAULT_MONITORED_SCOPE)],
      ["Próg punktualności", `${intOr(m.on_time_threshold_minutes, 5)} min`],
      ["Monitorowane stacje", String(intOr(m.monitored_stations))],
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

  /* ---------- Stations summary strip & train list ---------- */

  function renderStationsSummary(doc) {
    const strip = document.createDocumentFragment();
    const selectFrag = document.createDocumentFragment();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "Wszystkie stacje";
    selectFrag.appendChild(allOpt);

    const seenStations = new Set();
    for (const route of doc.routes) {
      const station = safeText(route.station_name);
      const courses = intOr(route.unique_courses);
      const carriers = normalizeCarriersList(route.carriers, route.carrier_code);

      const chip = document.createElement("span");
      chip.className = "station-chip";
      const label = document.createTextNode(`${station}: `);
      const count = document.createElement("strong");
      count.textContent = String(courses);
      chip.append(label, count, createCarrierBadgesGroup(carriers));
      strip.appendChild(chip);

      if (!seenStations.has(station)) {
        seenStations.add(station);
        const opt = document.createElement("option");
        opt.value = station;
        opt.textContent = `${station} (${courses})`;
        selectFrag.appendChild(opt);
      }
    }

    els.stationsSummary.replaceChildren(strip);
    els.stationFilter.replaceChildren(selectFrag);
    if (!seenStations.has(state.stationFilter)) {
      state.stationFilter = "";
    }
    els.stationFilter.value = state.stationFilter;
  }

  function renderItems() {
    const all = state.items;
    const filtered = all.filter((item) => {
      if (state.problemOnly && item.status.severity < 2) {
        return false;
      }
      if (state.stationFilter && item.stationName !== state.stationFilter) {
        return false;
      }
      return true;
    });

    const unitLabel = all.length > 0 && all[0].kind === "train" ? "kursów" : "stacji";
    els.routesCount.textContent = `${filtered.length} / ${all.length} ${unitLabel}`;

    if (filtered.length === 0) {
      const li = document.createElement("li");
      li.className = "routes-empty";
      li.textContent = all.length === 0
        ? "Brak obserwowanych pociągów w bazie dla tej daty."
        : "Brak pociągów spełniających wybrane filtry.";
      els.routesList.replaceChildren(li);
      return;
    }

    const scale = Math.max(
      15,
      ...filtered.map((item) => item.delayMinutes ?? 0)
    );
    const fragment = document.createDocumentFragment();

    for (const item of filtered) {
      const li = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      const isSelected = item.key === state.selectedItemKey;
      button.className = "route-item" + (isSelected ? " route-item--selected" : "");
      button.setAttribute("aria-pressed", isSelected ? "true" : "false");

      const top = document.createElement("div");
      top.className = "route-item__top";
      const idGroup = document.createElement("span");
      idGroup.className = "route-item__id";

      const train = document.createElement("span");
      train.className = "route-item__train";
      train.textContent = item.trainNumber;
      idGroup.appendChild(train);

      if (item.trainName) {
        const nameEl = document.createElement("span");
        nameEl.className = "route-item__name";
        nameEl.textContent = `„${item.trainName}”`;
        idGroup.appendChild(nameEl);
      }

      idGroup.appendChild(createCarrierBadgesGroup(item.carriers));

      const tag = document.createElement("span");
      tag.className = `status-tag status-tag--${item.status.tone}`;
      tag.textContent = item.status.label;
      top.append(idGroup, tag);

      const station = document.createElement("p");
      station.className = "route-item__station";
      station.textContent = `Stacja pomiaru: ${item.stationName}`;

      const track = document.createElement("div");
      track.className = "route-item__bar-track";
      const fill = document.createElement("div");
      fill.className = `route-item__bar-fill route-item__bar-fill--${item.status.tone}`;
      const widthPct = item.uniqueCourses === 0
        ? 0
        : item.status.severity === 3 && (item.delayMinutes ?? 0) === 0
          ? 100
          : Math.min(100, Math.max((item.delayMinutes ?? 0) > 0 ? 8 : 3, Math.round(((item.delayMinutes ?? 0) / scale) * 100)));
      fill.style.width = `${widthPct}%`;
      track.appendChild(fill);

      const metrics = document.createElement("div");
      metrics.className = "route-item__metrics";
      const left = document.createElement("span");
      if (item.kind === "train") {
        left.textContent = item.status.severity === 3
          ? "Kurs odwołany na monitorowanej stacji"
          : `Opóźnienie: +${fmt(item.delayMinutes, 0)} min`;
      } else {
        left.textContent = item.uniqueCourses === 0
          ? "Brak zapisów dla tej daty"
          : item.delayMinutes === null
            ? "Brak kursów nieodwołanych"
            : `Maks: +${fmt(item.delayMinutes, 0)} min · Śr: ${fmt(item.meanDelayMinutes, 1)} min`;
      }
      const right = document.createElement("span");
      right.textContent = item.kind === "train"
        ? `Zapisów kursu: ${item.snapshotsCount}`
        : `Kursy: ${item.uniqueCourses} · Opóźn.: ${item.delayedCourses} · Odwoł.: ${item.cancelledCourses}`;
      metrics.append(left, right);

      button.append(top, station, track, metrics);
      button.addEventListener("click", () => {
        state.selectedItemKey = item.key;
        els.receiptRouteSelect.value = item.key;
        renderItems();
        renderReceipt();
      });

      li.appendChild(button);
      fragment.appendChild(li);
    }
    els.routesList.replaceChildren(fragment);
  }

  function populateReceiptSelect() {
    const fragment = document.createDocumentFragment();
    for (const item of state.items) {
      const opt = document.createElement("option");
      opt.value = item.key;
      const namePart = item.trainName ? ` „${item.trainName}”` : "";
      const carrierLabel = item.carriers.length > 0 ? item.carriers.join(", ") : EMPTY_CARRIER_LABEL;
      opt.textContent =
        `${item.trainNumber}${namePart} [${carrierLabel}] — ${item.stationName} (${item.status.label})`;
      fragment.appendChild(opt);
    }
    els.receiptRouteSelect.replaceChildren(fragment);

    const keys = state.items.map((item) => item.key);
    if (!keys.includes(state.selectedItemKey)) {
      state.selectedItemKey = keys.length > 0 ? keys[0] : null;
    }
    if (state.selectedItemKey !== null) {
      els.receiptRouteSelect.value = state.selectedItemKey;
    }
  }

  /* ---------- Receipt (canvas -> PNG) ---------- */

  function selectedItem() {
    return state.items.find((item) => item.key === state.selectedItemKey) || null;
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
    const item = selectedItem();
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
    ctx.fillText("MONITOR OPÓŹNIEŃ KOLEJOWYCH", 320, 98);
    ctx.fillStyle = isDemo ? "#b45309" : "#15803d";
    ctx.font = "700 17px ui-monospace, Consolas, monospace";
    ctx.fillText(`TRYB: ${isDemo ? "DEMO" : "LIVE"}  |  DATA: ${safeText(doc.operating_date)}`, 320, 130);
    ctx.textAlign = "left";
    drawDivider(ctx, 152);

    let y = 190;
    let lostLabel = "—";
    let lostRed = false;
    if (item) {
      const trainLabel = item.trainName ? `${item.trainNumber} ${item.trainName}` : item.trainNumber;
      drawRow(ctx, "POCIĄG", trainLabel.slice(0, 26), y, true);
      y += 34;
      const carrierText = item.carriers.length > 0 ? item.carriers.join(", ") : EMPTY_CARRIER_LABEL;
      drawRow(ctx, "PRZEWOŹNIK", carrierText.slice(0, 22), y);
      y += 34;
      ctx.font = "20px ui-monospace, Consolas, monospace";
      ctx.fillStyle = "#111827";
      ctx.fillText("STACJA POMIARU:", 40, y);
      y += 28;
      ctx.font = "700 20px ui-monospace, Consolas, monospace";
      for (const line of wrapLines(ctx, item.stationName, 560).slice(0, 2)) {
        ctx.fillText(line, 40, y);
        y += 28;
      }
      y += 8;
      drawDivider(ctx, y);
      y += 38;

      drawRow(ctx, "STATUS", item.status.label, y, true);
      y += 34;
      drawRow(ctx, "OPÓŹNIENIE", item.delayMinutes === null ? "—" : `+${Math.trunc(item.delayMinutes)} min`, y, true);
      y += 34;
      drawRow(ctx, "ZAPISÓW KURSU", String(item.snapshotsCount), y);
      y += 34;

      if (item.uniqueCourses === 0) {
        lostLabel = "BRAK DANYCH";
      } else if (item.status.severity === 3) {
        lostLabel = "ODWOŁANY";
        lostRed = true;
      } else {
        lostLabel = `${Math.trunc(item.delayMinutes ?? 0)} MIN`;
        lostRed = (item.delayMinutes ?? 0) >= 15;
      }
    } else {
      drawRow(ctx, "ZAKRES", "BRAK KURSÓW", y, true);
      y += 38;
    }

    drawDivider(ctx, y);
    y += 38;
    const s = doc.summary;
    drawRow(ctx, "PUNKTUALNOŚĆ (MONITOR.)", fmt(s.punctuality_percent, 1, "%"), y);
    y += 32;
    drawRow(ctx, "KURSY / ODWOŁANIA", `${intOr(s.unique_courses)} / ${intOr(s.cancelled_courses)}`, y);
    y += 32;
    if (doc.network_stats && numOrNull(doc.network_stats.total_trains) !== null) {
      drawRow(ctx, "POCIĄGI W POLSCE", fmtInt(doc.network_stats.total_trains), y);
      y += 32;
    }
    y += 8;
    drawDivider(ctx, y);
    y += 44;

    ctx.fillStyle = "#0f172a";
    ctx.font = "700 22px ui-monospace, Consolas, monospace";
    ctx.fillText("STRACONY CZAS:", 40, y);
    ctx.textAlign = "right";
    ctx.fillStyle = lostRed ? "#b91c1c" : "#0f172a";
    ctx.font = "700 28px ui-monospace, Consolas, monospace";
    ctx.fillText(lostLabel, 600, y);
    ctx.textAlign = "left";

    y += 36;
    if (state.customNote) {
      ctx.fillStyle = "#334155";
      ctx.font = "italic 18px ui-monospace, Consolas, monospace";
      for (const line of wrapLines(ctx, `UWAGA: ${state.customNote}`, 560).slice(0, 2)) {
        ctx.fillText(line, 40, y);
        y += 24;
      }
    }

    drawDivider(ctx, 704);
    drawBarcode(ctx, `${safeText(doc.operating_date)}-${item ? item.trainNumber : "ALL"}-${lostLabel}`, 726);

    ctx.textAlign = "center";
    ctx.fillStyle = "#475569";
    ctx.font = "15px ui-monospace, Consolas, monospace";
    ctx.fillText(`WYGENEROWANO: ${safeText(doc.generated_at_utc)}`, 320, 808);
    ctx.fillText(
      isDemo ? "DANE DEMO — NIE SĄ DANYMI Z ŻYWEGO API" : "MAŁOPOLSKA · PODKARPACIE · WARSZAWA ZACH.",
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
    const item = selectedItem();
    const slug = safeText(item ? item.trainNumber : "raport", "raport").replace(/[^A-Za-z0-9_-]/g, "_");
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
      state.items = buildDisplayItems(doc);

      renderTopBar(doc);
      renderStaleWarning(doc);
      renderKpis(doc);
      renderNetworkStats(doc);
      renderMethodology(doc);
      renderChart();
      renderStationsSummary(doc);
      populateReceiptSelect();
      renderItems();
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
      renderItems();
    }
  });

  els.stationFilter.addEventListener("change", () => {
    state.stationFilter = els.stationFilter.value;
    if (state.doc) {
      renderItems();
    }
  });

  els.receiptRouteSelect.addEventListener("change", () => {
    state.selectedItemKey = els.receiptRouteSelect.value;
    if (state.doc) {
      renderItems();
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
