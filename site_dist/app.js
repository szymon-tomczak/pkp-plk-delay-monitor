(() => {
  "use strict";

  const STATS_URL = "./stats.json";
  const SUPPORTED_SCHEMA_VERSION = 1;
  const STALE_DATA_THRESHOLD_HOURS = 30;
  const STALE_DATA_THRESHOLD_MS = STALE_DATA_THRESHOLD_HOURS * 60 * 60 * 1000;
  const ACTIVE_DEPARTURE_GRACE_MS = 5 * 60 * 1000;
  const SVG_NS = "http://www.w3.org/2000/svg";
  const DEFAULT_MONITORED_SCOPE =
    "Małopolska, Podkarpacie (w tym kierunek Kraków–Krosno z odcinkiem ZKA do Zagórza) " +
    "oraz węzeł Warszawa Zachodnia.";
  const EMPTY_CARRIER_LABEL = "brak przewoźnika";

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

  /* ---------- Schematic map topology (non-interactive, color = mean departure delay) ---------- */

  const MAP_NODES = [
    {
      id: "warszawa",
      routeKey: "ST-33506",
      stationName: "Warszawa Zachodnia",
      shortLabel: "Warszawa Zach.",
      x: 132,
      y: 34,
      labelX: 146,
      labelY: 31,
      subX: 146,
      subY: 42,
      anchor: "start",
      monitored: true,
    },
    {
      id: "krakow",
      routeKey: "ST-80416",
      stationName: "Kraków Główny",
      shortLabel: "Kraków Gł.",
      x: 92,
      y: 136,
      labelX: 92,
      labelY: 158,
      subX: 92,
      subY: 169,
      anchor: "middle",
      monitored: true,
    },
    {
      id: "tarnow",
      routeKey: "ST-80630",
      stationName: "Tarnów",
      shortLabel: "Tarnów",
      x: 184,
      y: 136,
      labelX: 184,
      labelY: 111,
      subX: 184,
      subY: 122,
      anchor: "middle",
      monitored: true,
    },
    {
      id: "rzeszow",
      routeKey: "ST-82669",
      stationName: "Rzeszów Główny",
      shortLabel: "Rzeszów Gł.",
      x: 306,
      y: 112,
      labelX: 306,
      labelY: 94,
      subX: 306,
      subY: 132,
      anchor: "middle",
      monitored: true,
    },
    {
      id: "jaslo",
      routeKey: "ST-83410",
      stationName: "Jasło",
      shortLabel: "Jasło",
      x: 214,
      y: 184,
      labelX: 198,
      labelY: 184,
      subX: 198,
      subY: 195,
      anchor: "end",
      monitored: true,
    },
    {
      id: "krosno",
      routeKey: "ST-83501",
      stationName: "Krosno",
      shortLabel: "Krosno",
      x: 274,
      y: 196,
      labelX: 274,
      labelY: 216,
      subX: 274,
      subY: 227,
      anchor: "middle",
      monitored: true,
    },
    {
      id: "zagorz",
      routeKey: null,
      stationName: "Zagórz",
      shortLabel: "Zagórz (ZKA)",
      x: 344,
      y: 196,
      labelX: 344,
      labelY: 216,
      subX: 344,
      subY: 227,
      anchor: "middle",
      monitored: false,
    },
  ];

  const SORT_DEFAULT_DIR = {
    time: "asc",
    train: "asc",
    status: "desc",
  };

  const state = {
    doc: null,
    trains: [],
    selectedRouteKey: "",
    stationTab: "departures",
    problemOnly: false,
    hideScheduled: false,
    searchQuery: "",
    sortBy: "time",
    sortDir: "asc",
    chartMetric: "punctuality",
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
    networkMap: $("network-map"),
    mapCaption: $("map-caption"),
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
    stationsGrid: $("stations-grid"),
    stationPlaceholder: $("station-placeholder"),
    stationBoardPanel: $("station-board-panel"),
    selectedStationName: $("selected-station-name"),
    selectedStationMeta: $("selected-station-meta"),
    tabDepartures: $("tab-departures"),
    tabArrivals: $("tab-arrivals"),
    tabDeparturesCount: $("tab-departures-count"),
    tabArrivalsCount: $("tab-arrivals-count"),
    stationCloseBtn: $("station-close-btn"),
    problemOnly: $("routes-problem-only"),
    hideScheduled: $("hide-scheduled-only"),
    trainSearch: $("train-search-input"),
    routesCount: $("routes-count"),
    timeColLabel: $("time-col-label"),
    sortButtons: Array.from(document.querySelectorAll(".sort-btn[data-sort]")),
    routesList: $("routes-list"),
    trendSub: $("trend-sub"),
    trendSelect: $("trend-metric-select"),
    trendChart: $("trend-chart"),
    trendNote: $("trend-note"),
    methodList: $("method-list"),
    methodNotes: $("method-notes"),
    schemaInfo: $("schema-info"),
  };

  /* ---------- Safe value & text helpers ---------- */

  function safeText(value, fallback = "—") {
    if (value === null || value === undefined) {
      return fallback;
    }
    const text = String(value).replace(/[\u0000-\u001F\u007F]/g, " ").trim();
    return text.length > 0 ? text : fallback;
  }

  function normalizeSearch(value) {
    return safeText(value, "")
      .toLowerCase()
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "");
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

  function parseIsoMs(isoUtc) {
    const raw = safeText(isoUtc, "");
    if (!raw) {
      return null;
    }
    const ms = Date.parse(raw);
    return Number.isFinite(ms) ? ms : null;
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

  function formatShortTime(isoUtc) {
    const raw = safeText(isoUtc, "");
    if (!raw) {
      return "—";
    }
    const date = new Date(raw);
    if (Number.isNaN(date.getTime())) {
      return raw;
    }
    try {
      return new Intl.DateTimeFormat("pl-PL", {
        timeZone: "Europe/Warsaw",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(date);
    } catch {
      return date.toISOString().slice(11, 16);
    }
  }

  function svgEl(name, attrs = {}) {
    const node = document.createElementNS(SVG_NS, name);
    for (const [key, value] of Object.entries(attrs)) {
      node.setAttribute(key, String(value));
    }
    return node;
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

  /* ---------- Normalization & classification ---------- */

  function createCarrierBadge(code) {
    const badge = document.createElement("span");
    const clean = safeText(code, "");
    if (!clean) {
      badge.className = "carrier-badge carrier-badge--empty";
      badge.textContent = EMPTY_CARRIER_LABEL;
      return badge;
    }
    const tone = CARRIER_TONES[clean.toUpperCase()] || "";
    badge.className = tone ? `carrier-badge carrier-badge--${tone}` : "carrier-badge";
    badge.textContent = clean;
    return badge;
  }

  function isZkaCorridorStation(stationName) {
    const norm = normalizeSearch(stationName);
    return norm.includes("krosno") || norm.includes("jaslo");
  }

  function buildTrains(doc) {
    if (!Array.isArray(doc.trains)) {
      return [];
    }
    return doc.trains.map((train, idx) => ({
      key: safeText(train.course_id, `course-${idx}`),
      routeKey: safeText(train.route_key, ""),
      stationName: safeText(train.station_name, "Stacja nieznana"),
      trainNumber: safeText(train.train_number, safeText(train.train_name, "Kurs bez numeru")),
      trainName: safeText(train.train_name, ""),
      carrierCode: safeText(train.carrier_code, ""),
      rawStatus: safeText(train.status, ""),
      isCancelled: train.is_cancelled === true || safeText(train.status, "") === "Cancelled",
      delayMinutes: numOrNull(train.delay_minutes),
      plannedArrival: safeText(train.planned_arrival, ""),
      actualArrival: safeText(train.actual_arrival, ""),
      arrivalDelayMinutes: numOrNull(train.arrival_delay_minutes),
      plannedDeparture: safeText(train.planned_departure, ""),
      actualDeparture: safeText(train.actual_departure, ""),
      departureDelayMinutes: numOrNull(train.departure_delay_minutes),
      snapshotsCount: intOr(train.snapshots_count, 1),
      lastRecordedAt: safeText(train.last_recorded_at, ""),
    }));
  }

  function getOnTimeThreshold(doc) {
    return intOr((doc && doc.methodology ? doc.methodology : {}).on_time_threshold_minutes, 5);
  }

  function classifyDepartureMean(meanDelay, activeCount, threshold = 5) {
    if (activeCount <= 0 || meanDelay === null) {
      return { label: "BRAK ODJAZDÓW", tone: "muted" };
    }
    if (meanDelay >= 15) {
      return { label: "DUŻE OPÓŹNIENIA", tone: "bad" };
    }
    if (meanDelay > threshold) {
      return { label: "OPÓŹNIONE", tone: "warn" };
    }
    return { label: "W NORMIE", tone: "good" };
  }

  function computeStationDepartureMetric(doc, route) {
    if (!route) {
      return { activeCount: 0, meanDelay: null };
    }
    const exportedCount = numOrNull(route.active_departures_count);
    const exportedMean = numOrNull(route.active_departures_mean_delay_minutes);
    if (exportedCount !== null) {
      return {
        activeCount: Math.max(0, Math.trunc(exportedCount)),
        meanDelay: exportedCount > 0 ? exportedMean : null,
      };
    }

    // Fallback for older stats.json without precomputed active_departures_* fields
    const refMs = parseIsoMs(doc.generated_at_utc) ?? Date.now();
    const cutoffMs = refMs - ACTIVE_DEPARTURE_GRACE_MS;
    const delays = [];
    for (const train of state.trains) {
      if (train.routeKey !== route.route_key) {
        continue;
      }
      if (train.isCancelled || train.rawStatus === "Completed") {
        continue;
      }
      const hasDep = Boolean(train.plannedDeparture || train.actualDeparture);
      if (!hasDep) {
        continue;
      }
      const depDelay = Math.max(0, train.departureDelayMinutes ?? train.delayMinutes ?? 0);
      const actualMs = parseIsoMs(train.actualDeparture);
      const plannedMs = parseIsoMs(train.plannedDeparture);
      const effMs = actualMs ?? (plannedMs !== null ? plannedMs + depDelay * 60000 : null);
      if (effMs === null || effMs >= cutoffMs) {
        delays.push(depDelay);
      }
    }
    if (delays.length === 0) {
      return { activeCount: 0, meanDelay: null };
    }
    const mean = delays.reduce((sum, v) => sum + v, 0) / delays.length;
    return { activeCount: delays.length, meanDelay: Math.round(mean * 100) / 100 };
  }

  function getStationEvents(routeKey, mode) {
    const result = [];
    for (const train of state.trains) {
      if (train.routeKey !== routeKey) {
        continue;
      }
      const hasArr = Boolean(train.plannedArrival || train.actualArrival);
      const hasDep = Boolean(train.plannedDeparture || train.actualDeparture);
      if (mode === "departures") {
        if (hasDep || (!hasArr && !hasDep)) {
          result.push(train);
        }
      } else if (hasArr) {
        result.push(train);
      }
    }
    return result;
  }

  function classifyBoardEvent(train, mode, threshold) {
    const eventDelay = mode === "departures"
      ? (train.departureDelayMinutes ?? train.delayMinutes)
      : (train.arrivalDelayMinutes ?? train.delayMinutes);
    const delayVal = eventDelay === null ? 0 : Math.max(0, eventDelay);

    if (train.isCancelled || train.rawStatus === "Cancelled") {
      return { label: "ODWOŁANY", tone: "bad", severity: 3, eventDelay: null };
    }
    if (train.rawStatus === "Scheduled") {
      if (delayVal > threshold) {
        return {
          label: "PLANOWANY · OPÓŹN.",
          tone: delayVal >= 15 ? "bad" : "warn",
          severity: 2,
          eventDelay: delayVal,
        };
      }
      return { label: "PLANOWANY", tone: "scheduled", severity: 0, eventDelay: delayVal };
    }
    if (train.rawStatus === "Completed") {
      if (delayVal > threshold) {
        return {
          label: "ZAKOŃCZONY · OPÓŹN.",
          tone: delayVal >= 15 ? "bad" : "warn",
          severity: 2,
          eventDelay: delayVal,
        };
      }
      return { label: "ZAKOŃCZONY", tone: "muted", severity: 1, eventDelay: delayVal };
    }
    if (delayVal > threshold) {
      return {
        label: "OPÓŹNIONY",
        tone: delayVal >= 15 ? "bad" : "warn",
        severity: 2,
        eventDelay: delayVal,
      };
    }
    return { label: "W NORMIE", tone: "good", severity: 1, eventDelay: delayVal };
  }

  function eventTimeInfo(train, mode) {
    const plannedIso = mode === "departures" ? train.plannedDeparture : train.plannedArrival;
    const actualIso = mode === "departures" ? train.actualDeparture : train.actualArrival;
    const plannedMs = parseIsoMs(plannedIso);
    const actualMs = parseIsoMs(actualIso);
    const sortMs = plannedMs ?? actualMs ?? Number.MAX_SAFE_INTEGER;
    return { plannedIso, actualIso, plannedMs, actualMs, sortMs };
  }

  /* ---------- Error & stale banners ---------- */

  function showError(message) {
    els.staleBanner.textContent = "";
    els.staleBanner.hidden = true;
    els.errorBanner.textContent = message;
    els.errorBanner.hidden = false;
    if (els.topBanner) {
      els.topBanner.dataset.mode = "error";
    }
    els.modeBadge.className = "led-badge led-badge--error";
    els.modeBadge.textContent = "BŁĄD DANYCH";
    els.modeNote.textContent = "Sprawdź dostępność pliku ./stats.json.";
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

  /* ---------- Top bar, KPIs, national stats, methodology ---------- */

  function renderTopBar(doc) {
    const isDemo = doc.demo_mode === true;
    if (els.topBanner) {
      els.topBanner.dataset.mode = isDemo ? "demo" : "live";
    }
    els.modeBadge.className = isDemo ? "led-badge led-badge--demo" : "led-badge led-badge--live";
    els.modeBadge.textContent = isDemo ? "TRYB DEMO" : "TRYB LIVE";
    els.modeNote.textContent = isDemo
      ? "Dane demonstracyjne z lokalnej bazy testowej (bez zapytań do żywego API)."
      : "Dane z lokalnej bazy LIVE (monitorowane stacje PKP PLK).";
    els.updatedAt.textContent = formatTimestamp(doc.generated_at_utc);
    els.updatedAt.title = safeText(doc.generated_at_utc);
    els.operatingDate.textContent = safeText(doc.operating_date);
    els.schemaInfo.textContent = `schema v${safeText(doc.schema_version)}`;

    const rawScope = safeText((doc.methodology || {}).monitored_scope, "");
    if (els.monitoredScope) {
      if (!rawScope) {
        els.monitoredScope.textContent = DEFAULT_MONITORED_SCOPE;
      } else if (normalizeSearch(rawScope).includes("zagorz")) {
        els.monitoredScope.textContent = rawScope;
      } else {
        els.monitoredScope.textContent = rawScope.replace(
          /Kraków[–-]Krosno/i,
          "Kraków–Krosno z odcinkiem ZKA do Zagórza"
        );
      }
    }
  }

  function renderKpis(doc) {
    const s = doc.summary;
    const threshold = getOnTimeThreshold(doc);
    const unique = intOr(s.unique_courses);
    const punctual = intOr(s.punctual_courses);
    const delayed = intOr(s.delayed_courses);
    const cancelled = intOr(s.cancelled_courses);
    const scheduled = intOr(s.scheduled_courses);
    const evaluated = punctual + delayed + cancelled;
    const snapshots = intOr(s.total_snapshots);
    const pct = numOrNull(s.punctuality_percent);
    const maxDelay = numOrNull(s.max_delay_minutes);

    const breakdownParts = [
      `Punktualne: ${punctual}`,
      `Opóźnione: ${delayed}`,
      `Odwołane: ${cancelled}`,
    ];
    if (scheduled > 0) {
      breakdownParts.push(`Planowane: ${scheduled}`);
    }
    els.kpiBreakdown.textContent = breakdownParts.join(" · ");

    els.kpiPunctuality.textContent = fmt(pct, 1, "%");
    els.kpiPunctuality.className = "kpi-card__value " + (
      pct === null ? "tone-muted" : pct >= 80 ? "tone-good" : pct >= 50 ? "tone-warn" : "tone-bad"
    );
    els.kpiPunctualitySub.textContent = evaluated === 0
      ? "brak rozpoczętych kursów dla tej daty"
      : `${punctual} z ${evaluated} rozpoczętych kursów (≤ ${threshold} min)`;

    els.kpiMeanDelay.textContent = fmt(s.mean_delay_minutes, 1, " min");
    els.kpiMeanDelay.className = "kpi-card__value " +
      (numOrNull(s.mean_delay_minutes) === null ? "tone-muted" : "tone-warn");
    els.kpiMeanDelaySub.textContent = "rozpoczęte/zakończone, nieodwołane";

    els.kpiMaxDelay.textContent = maxDelay === null ? "—" : `${Math.trunc(maxDelay)} min`;
    els.kpiMaxDelay.className = "kpi-card__value " +
      (maxDelay === null ? "tone-muted" : maxDelay >= 15 ? "tone-bad" : "");
    els.kpiMaxDelaySub.textContent = "największe opóźnienie rozpoczętego kursu";

    els.kpiRuns.textContent = fmtInt(unique);
    els.kpiRuns.className = "kpi-card__value " + (unique === 0 ? "tone-muted" : "");
    els.kpiRunsSub.textContent = scheduled > 0
      ? `planowane: ${scheduled} · odwołane: ${cancelled} · zapisów: ${snapshots}`
      : `w tym odwołane: ${cancelled} · zapisów w bazie: ${snapshots}`;
  }

  function renderNetworkStats(doc) {
    const net = doc.network_stats;
    if (!net || typeof net !== "object") {
      els.networkSection.hidden = true;
      return;
    }
    els.networkSection.hidden = false;
    els.networkDate.textContent = `POLSKA · ${safeText(net.operating_date, safeText(doc.operating_date))}`;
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
      ["Monitorowany rejon", safeText(m.monitored_scope, DEFAULT_MONITORED_SCOPE)],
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

  /* ---------- Corner Schematic SVG Map (non-clickable, mean departure delay color) ---------- */

  function statusColor(tone) {
    if (tone === "bad") {
      return "#ff4d5e";
    }
    if (tone === "warn") {
      return "#ffb300";
    }
    if (tone === "good") {
      return "#4ade80";
    }
    return "#64748b";
  }

  function matchNodeRoute(doc, node) {
    const routes = Array.isArray(doc.routes) ? doc.routes : [];
    const byKey = routes.find((r) => safeText(r.route_key, "") === node.routeKey);
    if (byKey) {
      return byKey;
    }
    const targetNorm = normalizeSearch(node.stationName);
    return routes.find((r) => normalizeSearch(r.station_name) === targetNorm) || null;
  }

  function renderSchematicMap(doc) {
    const W = 380;
    const H = 234;
    const threshold = getOnTimeThreshold(doc);
    const svg = svgEl("svg", {
      viewBox: `0 0 ${W} ${H}`,
      role: "img",
      "aria-label": "Schematyczna mapa monitorowanych stacji z kolorami według średniego opóźnienia odjazdów",
    });

    for (let x = 24; x < W; x += 36) {
      svg.appendChild(svgEl("line", { x1: x, y1: 8, x2: x, y2: H - 8, stroke: "#101927", "stroke-width": 1 }));
    }
    for (let y = 24; y < H; y += 36) {
      svg.appendChild(svgEl("line", { x1: 8, y1: y, x2: W - 8, y2: y, stroke: "#101927", "stroke-width": 1 }));
    }

    svg.appendChild(svgEl("path", { class: "map-line", d: "M 132 34 L 132 92 L 92 136" }));
    svg.appendChild(svgEl("path", { class: "map-line", d: "M 92 136 L 184 136 L 306 112" }));
    svg.appendChild(svgEl("path", { class: "map-line map-line--podkarpacie", d: "M 184 136 L 214 184 L 274 196" }));
    svg.appendChild(svgEl("path", { class: "map-line--zka", d: "M 274 196 L 344 196" }));

    const cmkLabel = svgEl("text", {
      x: 138,
      y: 78,
      fill: "#5b7290",
      "font-family": "var(--font-mono)",
      "font-size": 8,
      "font-weight": 700,
    });
    cmkLabel.textContent = "CMK / E65";
    svg.appendChild(cmkLabel);

    const zkaLineLabel = svgEl("text", {
      x: 309,
      y: 187,
      "text-anchor": "middle",
      fill: "#fb923c",
      "font-family": "var(--font-mono)",
      "font-size": 8.5,
      "font-weight": 800,
    });
    zkaLineLabel.textContent = "ZKA";
    svg.appendChild(zkaLineLabel);

    let stationsWithDepartures = 0;

    for (const node of MAP_NODES) {
      const route = node.monitored ? matchNodeRoute(doc, node) : null;
      const metric = node.monitored
        ? computeStationDepartureMetric(doc, route)
        : { activeCount: 0, meanDelay: null };
      const nodeStatus = node.monitored
        ? classifyDepartureMean(metric.meanDelay, metric.activeCount, threshold)
        : { label: "ZKA", tone: "muted" };

      if (node.monitored && metric.activeCount > 0) {
        stationsWithDepartures += 1;
      }

      const g = svgEl("g", { class: "map-node" });
      const color = node.monitored ? statusColor(nodeStatus.tone) : "#fb923c";

      if (node.monitored && metric.activeCount > 0) {
        g.appendChild(svgEl("circle", {
          class: "map-node__ring",
          cx: node.x,
          cy: node.y,
          r: 10,
          stroke: color,
        }));
      }

      if (node.monitored) {
        g.appendChild(svgEl("rect", {
          class: "map-node__core",
          x: node.x - 5.5,
          y: node.y - 5.5,
          width: 11,
          height: 11,
          fill: color,
        }));
      } else {
        g.appendChild(svgEl("polygon", {
          class: "map-node__core",
          points: `${node.x},${node.y - 6} ${node.x + 6},${node.y} ${node.x},${node.y + 6} ${node.x - 6},${node.y}`,
          fill: "#fb923c",
        }));
      }

      const label = svgEl("text", {
        class: "map-node__label",
        x: node.labelX,
        y: node.labelY,
        "text-anchor": node.anchor,
      });
      label.textContent = node.shortLabel;
      g.appendChild(label);

      if (node.monitored) {
        const sub = svgEl("text", {
          class: "map-node__sub",
          x: node.subX,
          y: node.subY,
          "text-anchor": node.anchor,
          fill: metric.activeCount > 0 ? color : "#64748b",
        });
        sub.textContent = metric.activeCount > 0 && metric.meanDelay !== null
          ? `śr. +${metric.meanDelay.toFixed(1)}m`
          : "brak odj.";
        g.appendChild(sub);
      }

      const title = svgEl("title");
      if (!node.monitored) {
        title.textContent = "Zagórz — punkt docelowy odcinka ZKA (Krosno → Zagórz)";
      } else if (metric.activeCount > 0 && metric.meanDelay !== null) {
        title.textContent =
          `${node.stationName}: średnie opóźnienie aktualnych i przyszłych odjazdów ` +
          `+${metric.meanDelay.toFixed(1)} min (${metric.activeCount} odjazdów)`;
      } else {
        title.textContent = `${node.stationName}: brak aktualnych lub przyszłych odjazdów w zrzucie`;
      }
      g.appendChild(title);

      svg.appendChild(g);
    }

    els.networkMap.replaceChildren(svg);
    if (stationsWithDepartures === 0) {
      els.mapCaption.textContent =
        "Brak aktualnych lub przyszłych odjazdów w bieżącym zrzucie — kolor węzłów oznacza średnie opóźnienie odjazdów.";
    } else {
      els.mapCaption.textContent =
        `Stacje z aktualnymi/przyszłymi odjazdami: ${stationsWithDepartures}/6. ` +
        "Kolor węzła = średnie opóźnienie odjazdów ze stacji.";
    }
  }

  /* ---------- Clickable Stations Grid & Arrivals / Departures Board ---------- */

  function renderStationsGrid(doc) {
    const threshold = getOnTimeThreshold(doc);
    const routes = Array.isArray(doc.routes) ? doc.routes : [];
    const frag = document.createDocumentFragment();

    const validKeys = new Set(routes.map((r) => safeText(r.route_key, "")));
    if (state.selectedRouteKey && !validKeys.has(state.selectedRouteKey)) {
      state.selectedRouteKey = "";
    }

    for (const route of routes) {
      const routeKey = safeText(route.route_key, "");
      const stationName = safeText(route.station_name, "Stacja");
      const isSelected = state.selectedRouteKey === routeKey;

      const depEvents = getStationEvents(routeKey, "departures");
      const arrEvents = getStationEvents(routeKey, "arrivals");
      const depCount = numOrNull(route.departures_count) !== null
        ? intOr(route.departures_count)
        : depEvents.length;
      const arrCount = numOrNull(route.arrivals_count) !== null
        ? intOr(route.arrivals_count)
        : arrEvents.length;
      const metric = computeStationDepartureMetric(doc, route);
      const depStatus = classifyDepartureMean(metric.meanDelay, metric.activeCount, threshold);

      const card = document.createElement("button");
      card.type = "button";
      card.className = `station-card station-card--${depStatus.tone}` +
        (isSelected ? " station-card--active" : "");
      card.setAttribute("aria-pressed", isSelected ? "true" : "false");

      const top = document.createElement("div");
      top.className = "station-card__top";

      const nameEl = document.createElement("span");
      nameEl.className = "station-card__name";
      nameEl.textContent = stationName;

      const meanBadge = document.createElement("span");
      meanBadge.className = `status-tag status-tag--${depStatus.tone}`;
      meanBadge.textContent = metric.activeCount > 0 && metric.meanDelay !== null
        ? `śr. +${metric.meanDelay.toFixed(1)} min`
        : "brak akt. odj.";

      top.append(nameEl, meanBadge);

      const statsRow = document.createElement("div");
      statsRow.className = "station-card__stats";

      const depSpan = document.createElement("span");
      depSpan.className = "station-card__stat";
      depSpan.textContent = `Odjazdy: ${depCount}`;

      const arrSpan = document.createElement("span");
      arrSpan.className = "station-card__stat";
      arrSpan.textContent = `Przyjazdy: ${arrCount}`;

      statsRow.append(depSpan, arrSpan);

      if (metric.activeCount > 0) {
        const activeSpan = document.createElement("span");
        activeSpan.className = "station-card__stat station-card__stat--accent";
        activeSpan.textContent = `Akt./przyszłe odj.: ${metric.activeCount}`;
        statsRow.appendChild(activeSpan);
      }

      card.append(top, statsRow);
      card.addEventListener("click", () => {
        if (state.selectedRouteKey === routeKey) {
          state.selectedRouteKey = "";
        } else {
          state.selectedRouteKey = routeKey;
        }
        renderStationsGrid(doc);
        renderStationBoard();
      });
      frag.appendChild(card);
    }

    els.stationsGrid.replaceChildren(frag);
  }

  function updateSortHeaders() {
    for (const btn of els.sortButtons) {
      const col = btn.dataset.sort;
      const colLabel = btn.dataset.label || col || "";
      const isActive = col === state.sortBy;
      btn.setAttribute("aria-pressed", isActive ? "true" : "false");
      btn.setAttribute(
        "aria-label",
        isActive
          ? `Sortuj według: ${colLabel} (${state.sortDir === "asc" ? "rosnąco" : "malejąco"})`
          : `Sortuj według: ${colLabel}`
      );
      btn.classList.toggle("sort-btn--active", isActive);
      const indicator = btn.querySelector(".sort-btn__dir");
      if (indicator) {
        indicator.textContent = isActive ? (state.sortDir === "asc" ? "▲" : "▼") : "↕";
      }
    }
  }

  function updateTabButtons(depCount, arrCount) {
    const isDep = state.stationTab === "departures";
    els.tabDepartures.classList.toggle("board-tab--active", isDep);
    els.tabDepartures.setAttribute("aria-selected", isDep ? "true" : "false");
    els.tabArrivals.classList.toggle("board-tab--active", !isDep);
    els.tabArrivals.setAttribute("aria-selected", !isDep ? "true" : "false");
    els.tabDeparturesCount.textContent = String(depCount);
    els.tabArrivalsCount.textContent = String(arrCount);
    els.timeColLabel.textContent = isDep ? "GODZINA ODJAZDU" : "GODZINA PRZYJAZDU";
  }

  function compareBoardRows(a, b) {
    const dir = state.sortDir === "asc" ? 1 : -1;
    let cmp = 0;
    if (state.sortBy === "time") {
      cmp = a.time.sortMs - b.time.sortMs;
    } else if (state.sortBy === "train") {
      cmp = a.train.trainNumber.localeCompare(b.train.trainNumber, "pl", { numeric: true });
      if (cmp === 0) {
        cmp = a.train.trainName.localeCompare(b.train.trainName, "pl");
      }
    } else {
      cmp = a.status.severity - b.status.severity;
      if (cmp === 0) {
        cmp = (a.status.eventDelay ?? -1) - (b.status.eventDelay ?? -1);
      }
    }
    if (cmp !== 0) {
      return cmp * dir;
    }
    if (a.time.sortMs !== b.time.sortMs) {
      return a.time.sortMs - b.time.sortMs;
    }
    return a.train.trainNumber.localeCompare(b.train.trainNumber, "pl", { numeric: true });
  }

  function renderStationBoard() {
    const doc = state.doc;
    if (!doc || !state.selectedRouteKey) {
      els.stationBoardPanel.hidden = true;
      els.stationPlaceholder.hidden = false;
      return;
    }

    const route = (doc.routes || []).find((r) => safeText(r.route_key, "") === state.selectedRouteKey);
    if (!route) {
      els.stationBoardPanel.hidden = true;
      els.stationPlaceholder.hidden = false;
      return;
    }

    els.stationPlaceholder.hidden = true;
    els.stationBoardPanel.hidden = false;

    const threshold = getOnTimeThreshold(doc);
    const stationName = safeText(route.station_name, "Stacja");
    const metric = computeStationDepartureMetric(doc, route);

    els.selectedStationName.textContent = stationName;
    els.selectedStationMeta.textContent = metric.activeCount > 0 && metric.meanDelay !== null
      ? `Średnie opóźnienie aktualnych i przyszłych odjazdów: +${metric.meanDelay.toFixed(1)} min (${metric.activeCount} odjazdów)`
      : "Brak aktualnych lub przyszłych odjazdów w bieżącym zrzucie.";

    const departures = getStationEvents(state.selectedRouteKey, "departures");
    const arrivals = getStationEvents(state.selectedRouteKey, "arrivals");
    updateTabButtons(departures.length, arrivals.length);
    updateSortHeaders();

    const mode = state.stationTab;
    const rawEvents = mode === "departures" ? departures : arrivals;
    const queryNorm = normalizeSearch(state.searchQuery);

    const rows = [];
    for (const train of rawEvents) {
      const status = classifyBoardEvent(train, mode, threshold);
      if (state.problemOnly && status.severity < 2) {
        continue;
      }
      if (state.hideScheduled && train.rawStatus === "Scheduled") {
        continue;
      }
      if (queryNorm) {
        const hay = normalizeSearch(`${train.trainNumber} ${train.trainName}`);
        if (!hay.includes(queryNorm)) {
          continue;
        }
      }
      rows.push({
        train,
        status,
        time: eventTimeInfo(train, mode),
      });
    }

    rows.sort(compareBoardRows);

    const modeLabel = mode === "departures" ? "odjazdów" : "przyjazdów";
    els.routesCount.textContent = `${rows.length} / ${rawEvents.length} ${modeLabel}`;

    if (rows.length === 0) {
      const li = document.createElement("li");
      li.className = "board-empty";
      li.textContent = rawEvents.length === 0
        ? `Brak zarejestrowanych ${modeLabel} dla stacji ${stationName} w bieżącym dniu.`
        : "Brak połączeń spełniających wybrane filtry.";
      els.routesList.replaceChildren(li);
      return;
    }

    const scale = Math.max(15, ...rows.map((r) => r.status.eventDelay ?? 0));
    const fragment = document.createDocumentFragment();

    for (const entry of rows) {
      const { train, status, time } = entry;
      const li = document.createElement("li");
      li.className = `board-row board-row--${status.tone}`;

      // Column 1: Planned & actual/estimated time
      const colTime = document.createElement("div");
      colTime.className = "board-row__time";
      const timeMain = document.createElement("div");
      timeMain.className = "board-row__time-main";

      const plannedText = time.plannedIso ? formatShortTime(time.plannedIso) : "—";
      const actualText = time.actualIso ? formatShortTime(time.actualIso) : "";
      const plannedEl = document.createElement("span");
      plannedEl.className = "board-row__clock";
      plannedEl.textContent = plannedText;
      timeMain.appendChild(plannedEl);

      if (
        !train.isCancelled &&
        actualText &&
        actualText !== plannedText &&
        (status.eventDelay ?? 0) > 0
      ) {
        const actualEl = document.createElement("span");
        actualEl.className = `board-row__clock-actual tone-${status.tone === "bad" ? "bad" : "warn"}`;
        actualEl.textContent = `→ ${actualText}`;
        timeMain.appendChild(actualEl);
      }

      const timeMeta = document.createElement("span");
      timeMeta.className = "board-row__time-meta";
      if (!time.plannedIso && !time.actualIso) {
        timeMeta.textContent = "Brak godziny w zapisie";
      } else if (train.rawStatus === "Scheduled") {
        timeMeta.textContent = mode === "departures" ? "Planowy odjazd" : "Planowy przyjazd";
      } else if (train.rawStatus === "Completed") {
        timeMeta.textContent = mode === "departures" ? "Odjazd zrealizowany" : "Przyjazd zrealizowany";
      } else if (train.isCancelled) {
        timeMeta.textContent = mode === "departures" ? "Odjazd odwołany" : "Przyjazd odwołany";
      } else {
        timeMeta.textContent = mode === "departures" ? "Odjazd (plan / szac.)" : "Przyjazd (plan / szac.)";
      }

      colTime.append(timeMain, timeMeta);

      // Column 2: Train number, name & metadata
      const colTrain = document.createElement("div");
      colTrain.className = "board-row__train";
      const trainLine = document.createElement("div");
      trainLine.className = "board-row__train-line";

      if (train.carrierCode) {
        trainLine.appendChild(createCarrierBadge(train.carrierCode));
      }

      const numEl = document.createElement("span");
      numEl.className = "board-row__number";
      numEl.textContent = train.trainNumber;
      trainLine.appendChild(numEl);

      if (train.trainName) {
        const nameEl = document.createElement("span");
        nameEl.className = "board-row__name";
        nameEl.textContent = `„${train.trainName}”`;
        trainLine.appendChild(nameEl);
      }
      colTrain.appendChild(trainLine);

      const tagsWrap = document.createElement("div");
      tagsWrap.className = "board-row__tags";
      if (isZkaCorridorStation(train.stationName)) {
        const zkaTag = document.createElement("span");
        zkaTag.className = "mini-tag mini-tag--zka";
        zkaTag.textContent = "Korytarz ZKA: Krosno → Zagórz";
        tagsWrap.appendChild(zkaTag);
      }
      const obsTag = document.createElement("span");
      obsTag.className = "mini-tag";
      obsTag.textContent = train.lastRecordedAt
        ? `Ostatni odczyt: ${formatShortTime(train.lastRecordedAt)}`
        : `Zapisów: ${train.snapshotsCount}`;
      tagsWrap.appendChild(obsTag);
      colTrain.appendChild(tagsWrap);

      // Column 3: Status & delay
      const colStatus = document.createElement("div");
      colStatus.className = "board-row__status";
      const statusTop = document.createElement("div");
      statusTop.className = "board-row__status-top";

      const statusTag = document.createElement("span");
      statusTag.className = `status-tag status-tag--${status.tone}`;
      statusTag.textContent = status.label;

      const delayText = document.createElement("span");
      delayText.className = "board-row__delay-text";
      if (status.severity === 3) {
        delayText.textContent = "Odwołany";
      } else if (train.rawStatus === "Scheduled") {
        delayText.textContent = (status.eventDelay ?? 0) > 0
          ? `+${Math.trunc(status.eventDelay)} min (prognoza)`
          : "Kurs nierozpoczęty";
      } else if (status.eventDelay === null) {
        delayText.textContent = "—";
      } else if (status.eventDelay === 0) {
        delayText.textContent = "Planowo (0 min)";
      } else {
        delayText.textContent = `+${Math.trunc(status.eventDelay)} min`;
      }
      statusTop.append(statusTag, delayText);

      const bar = document.createElement("div");
      bar.className = "delay-bar";
      const fill = document.createElement("div");
      fill.className = `delay-bar__fill delay-bar__fill--${status.tone}`;
      const isUnstartedOnTime = train.rawStatus === "Scheduled" && (status.eventDelay ?? 0) === 0;
      const widthPct = isUnstartedOnTime
        ? 0
        : status.severity === 3
          ? 100
          : Math.min(
              100,
              Math.max(
                (status.eventDelay ?? 0) > 0 ? 10 : 4,
                Math.round(((status.eventDelay ?? 0) / scale) * 100)
              )
            );
      fill.style.width = `${widthPct}%`;
      bar.appendChild(fill);
      colStatus.append(statusTop, bar);

      li.append(colTime, colTrain, colStatus);
      fragment.appendChild(li);
    }

    els.routesList.replaceChildren(fragment);
  }

  /* ---------- Trend chart (inline SVG built with createElementNS) ---------- */

  const METRICS = {
    punctuality: { key: "punctuality_percent", unit: "%", digits: 1, fixedMax: 100 },
    mean: { key: "mean_delay_minutes", unit: " min", digits: 1, fixedMax: null },
    max: { key: "max_delay_minutes", unit: " min", digits: 0, fixedMax: null },
  };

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

    const W = 760;
    const H = 260;
    const pad = { l: 52, r: 24, t: 18, b: 42 };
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
    let validCount = 0;
    for (const p of points) {
      if (p.value === null) {
        open = false;
        continue;
      }
      path += `${open ? "L" : "M"}${xOf(p).toFixed(1)} ${yOf(p.value).toFixed(1)} `;
      open = true;
      validCount += 1;
    }
    if (path && validCount >= 2) {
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
        const dot = svgEl("rect", {
          class: "chart__point",
          x: x - 4,
          y: yOf(p.value) - 4,
          width: 8,
          height: 8,
        });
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

  /* ---------- Loading & Event Wiring ---------- */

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
      state.trains = buildTrains(doc);

      renderTopBar(doc);
      renderStaleWarning(doc);
      renderKpis(doc);
      renderNetworkStats(doc);
      renderSchematicMap(doc);
      renderStationsGrid(doc);
      renderStationBoard();
      renderChart();
      renderMethodology(doc);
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

  els.tabDepartures.addEventListener("click", () => {
    state.stationTab = "departures";
    renderStationBoard();
  });

  els.tabArrivals.addEventListener("click", () => {
    state.stationTab = "arrivals";
    renderStationBoard();
  });

  els.stationCloseBtn.addEventListener("click", () => {
    state.selectedRouteKey = "";
    if (state.doc) {
      renderStationsGrid(state.doc);
    }
    renderStationBoard();
  });

  els.trendSelect.addEventListener("change", () => {
    state.chartMetric = els.trendSelect.value;
    if (state.doc) {
      renderChart();
    }
  });

  els.problemOnly.addEventListener("change", () => {
    state.problemOnly = els.problemOnly.checked;
    renderStationBoard();
  });

  els.hideScheduled.addEventListener("change", () => {
    state.hideScheduled = els.hideScheduled.checked;
    renderStationBoard();
  });

  els.trainSearch.addEventListener("input", () => {
    state.searchQuery = els.trainSearch.value;
    renderStationBoard();
  });

  for (const btn of els.sortButtons) {
    btn.addEventListener("click", () => {
      const col = btn.dataset.sort;
      if (!col) {
        return;
      }
      if (state.sortBy === col) {
        state.sortDir = state.sortDir === "asc" ? "desc" : "asc";
      } else {
        state.sortBy = col;
        state.sortDir = SORT_DEFAULT_DIR[col] || "asc";
      }
      renderStationBoard();
    });
  }

  void loadStats();
})();
