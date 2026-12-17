(() => {
  "use strict";

  const STATS_URL = "./stats.json";
  const SUPPORTED_SCHEMA_VERSION = 1;
  const STALE_DATA_THRESHOLD_HOURS = 30;
  const STALE_DATA_THRESHOLD_MS = STALE_DATA_THRESHOLD_HOURS * 60 * 60 * 1000;
  const SVG_NS = "http://www.w3.org/2000/svg";
  const DEFAULT_MONITORED_SCOPE =
    "Małopolska, Podkarpacie (w tym kierunek Kraków–Krosno z odcinkiem ZKA do Zagórza) " +
    "oraz węzeł Warszawa Zachodnia — wszyscy przewoźnicy: IC, REGIO, KMŁ i inni.";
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

  const AMENITY_META = {
    ac: { label: "Klimatyzacja", short: "AC" },
    wifi: { label: "Wi-Fi", short: "Wi-Fi" },
    power: { label: "Gniazdka 230V", short: "230V" },
    bike: { label: "Przewóz rowerów", short: "Rower" },
    wheelchair: { label: "Miejsca dla osób z niepełnosprawnością", short: "PRN" },
    bar: { label: "Wagon gastronomiczny / Bar", short: "BAR" },
    quiet: { label: "Strefa ciszy", short: "Cisza" },
  };

  /* ---------- Indicative train consist catalog (orientation-only) ---------- */

  const CONSIST_CATALOG = {
    wetlina: {
      id: "wetlina",
      isCatalogMatch: true,
      title: "IC Wetlina",
      corridor: "Kraków Główny – Tarnów – Jasło – Krosno (+ ZKA → Zagórz)",
      tractionLabel: "Trakcja spalinowa / zmiana trakcji + ZKA",
      carrierDefault: "IC",
      numberDefault: "IC Wetlina",
      hasZka: true,
      zkaTitle: "Odcinek ZKA: Krosno → Zagórz",
      zkaDescription:
        "Na odcinku Krosno – Zagórz funkcjonuje Zastępcza Komunikacja Autobusowa (ZKA) " +
        "skomunikowana z pociągiem dalekobieżnym.",
      vehicles: [
        {
          kind: "loco",
          traction: "diesel",
          code: "SU160",
          label: "Lok. spalinowa",
          cls: "LOK",
          amenities: [],
        },
        {
          kind: "coach",
          code: "Wagon 1",
          label: "1 kl. · przedziały",
          cls: "1",
          amenities: ["ac", "wifi", "power", "quiet"],
        },
        {
          kind: "coach",
          code: "Wagon 2",
          label: "2 kl. · PRN / rowery",
          cls: "2",
          amenities: ["ac", "wifi", "power", "bike", "wheelchair"],
        },
        {
          kind: "coach",
          code: "Wagon 3",
          label: "2 kl. · bezprzedz.",
          cls: "2",
          amenities: ["ac", "wifi", "power"],
        },
        {
          kind: "coach",
          code: "Wagon 4",
          label: "2 kl. · przedziały",
          cls: "2",
          amenities: ["ac", "power"],
        },
      ],
    },
    bieszczady_ic: {
      id: "bieszczady_ic",
      isCatalogMatch: true,
      title: "IC Bieszczady",
      corridor: "Kraków Główny – Tarnów – Jasło – Krosno (+ ZKA → Zagórz)",
      tractionLabel: "Spalinowy zespół trakcyjny (SD85 / SN84) + ZKA",
      carrierDefault: "IC",
      numberDefault: "IC Bieszczady",
      hasZka: true,
      zkaTitle: "Odcinek ZKA: Krosno → Zagórz",
      zkaDescription:
        "Na odcinku Krosno – Zagórz pasażerowie przesiadają się do autobusu ZKA " +
        "(Zastępcza Komunikacja Autobusowa) do stacji Zagórz.",
      vehicles: [
        {
          kind: "dmu-head",
          traction: "diesel",
          code: "Człon A",
          label: "1/2 kl. · kabina",
          cls: "1/2",
          amenities: ["ac", "wifi", "power", "quiet"],
        },
        {
          kind: "dmu-mid",
          traction: "diesel",
          code: "Człon B",
          label: "2 kl. · PRN / rowery",
          cls: "2",
          amenities: ["ac", "wifi", "power", "bike", "wheelchair"],
        },
        {
          kind: "dmu-tail",
          traction: "diesel",
          code: "Człon C",
          label: "2 kl. · kabina",
          cls: "2",
          amenities: ["ac", "wifi", "power"],
        },
      ],
    },
    bieszczady_pr: {
      id: "bieszczady_pr",
      isCatalogMatch: true,
      title: "REGIO Bieszczady",
      corridor: "Jasło – Krosno (+ odcinek ZKA → Zagórz)",
      tractionLabel: "Spalinowy autobus szynowy (SA135 / SA134) + ZKA",
      carrierDefault: "PR",
      numberDefault: "REG Bieszczady",
      hasZka: true,
      zkaTitle: "Odcinek ZKA: Krosno → Zagórz",
      zkaDescription:
        "Na linii 108 na odcinku Krosno – Zagórz może obowiązywać przesiadka na autobus ZKA.",
      vehicles: [
        {
          kind: "dmu-head",
          traction: "diesel",
          code: "Człon A",
          label: "2 kl. · niskopodł.",
          cls: "2",
          amenities: ["ac", "bike", "wheelchair"],
        },
        {
          kind: "dmu-tail",
          traction: "diesel",
          code: "Człon B",
          label: "2 kl. · kabina",
          cls: "2",
          amenities: ["ac", "power"],
        },
      ],
    },
    malinowski: {
      id: "malinowski",
      isCatalogMatch: true,
      title: "IC Malinowski",
      corridor: "Warszawa – Kraków – Tarnów – Rzeszów / Krynica",
      tractionLabel: "Trakcja elektryczna (EU160 / EP09 + wagony)",
      carrierDefault: "IC",
      numberDefault: "IC Malinowski",
      hasZka: false,
      vehicles: [
        {
          kind: "loco",
          traction: "electric",
          code: "EU160",
          label: "Lok. elektryczna",
          cls: "LOK",
          amenities: [],
        },
        {
          kind: "coach",
          code: "Wagon 1",
          label: "1 kl. · przedziały",
          cls: "1",
          amenities: ["ac", "wifi", "power", "quiet"],
        },
        {
          kind: "coach",
          code: "Wagon 2",
          label: "WARS · Bar",
          cls: "BAR",
          amenities: ["ac", "bar", "power"],
        },
        {
          kind: "coach",
          code: "Wagon 3",
          label: "2 kl. · PRN",
          cls: "2",
          amenities: ["ac", "wifi", "power", "wheelchair"],
        },
        {
          kind: "coach",
          code: "Wagon 4",
          label: "2 kl. · rowery",
          cls: "2",
          amenities: ["ac", "wifi", "power", "bike"],
        },
        {
          kind: "coach",
          code: "Wagon 5",
          label: "2 kl. · bezprzedz.",
          cls: "2",
          amenities: ["ac", "power"],
        },
      ],
    },
    kml_ska: {
      id: "kml_ska",
      isCatalogMatch: true,
      title: "Koleje Małopolskie (SKA / Impuls)",
      corridor: "Aglomeracja krakowska · Małopolska",
      tractionLabel: "Elektryczny zespół trakcyjny (Impuls 31WE / 45WE)",
      carrierDefault: "KMŁ",
      numberDefault: "KMŁ SKA",
      hasZka: false,
      vehicles: [
        {
          kind: "emu-head",
          traction: "electric",
          code: "Człon A",
          label: "2 kl. · niskopodł.",
          cls: "2",
          amenities: ["ac", "wifi", "power", "wheelchair"],
        },
        {
          kind: "emu-mid",
          traction: "electric",
          code: "Człon B",
          label: "2 kl.",
          cls: "2",
          amenities: ["ac", "wifi", "power"],
        },
        {
          kind: "emu-mid",
          traction: "electric",
          code: "Człon C",
          label: "2 kl. · rowery",
          cls: "2",
          amenities: ["ac", "wifi", "power", "bike"],
        },
        {
          kind: "emu-tail",
          traction: "electric",
          code: "Człon D",
          label: "2 kl.",
          cls: "2",
          amenities: ["ac", "wifi", "power"],
        },
      ],
    },
  };

  /* ---------- Schematic map topology ---------- */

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
      anchor: "start",
      pillOffsetX: 14,
      pillOffsetY: 16,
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
      labelY: 160,
      anchor: "middle",
      pillOffsetX: -78,
      pillOffsetY: -28,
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
      labelY: 121,
      anchor: "middle",
      pillOffsetX: -32,
      pillOffsetY: -34,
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
      labelY: 96,
      anchor: "middle",
      pillOffsetX: -48,
      pillOffsetY: 16,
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
      labelY: 188,
      anchor: "end",
      pillOffsetX: -94,
      pillOffsetY: 12,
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
      labelY: 218,
      anchor: "middle",
      pillOffsetX: -32,
      pillOffsetY: -34,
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
      labelY: 218,
      anchor: "middle",
      pillOffsetX: 0,
      pillOffsetY: 0,
      monitored: false,
    },
  ];

  const state = {
    doc: null,
    items: [],
    problemOnly: false,
    stationFilter: "",
    carrierFilter: "",
    searchQuery: "",
    chartMetric: "punctuality",
    lastFocusedElement: null,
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
    mapResetBtn: $("map-reset-btn"),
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
    carrierFilter: $("carrier-filter-select"),
    trainSearch: $("train-search-input"),
    problemOnly: $("routes-problem-only"),
    quickWetlinaBtn: $("quick-wetlina-btn"),
    quickBieszczadyBtn: $("quick-bieszczady-btn"),
    routesCount: $("routes-count"),
    routesList: $("routes-list"),
    trendSub: $("trend-sub"),
    trendSelect: $("trend-metric-select"),
    trendChart: $("trend-chart"),
    trendNote: $("trend-note"),
    methodList: $("method-list"),
    methodNotes: $("method-notes"),
    schemaInfo: $("schema-info"),
    modal: $("details-modal"),
    modalCloseBtn: $("modal-close-btn"),
    modalCarriers: $("modal-carriers"),
    modalStatusTag: $("modal-status-tag"),
    modalSourceTag: $("modal-source-tag"),
    modalTitle: $("modal-train-title"),
    modalSubtitle: $("modal-train-subtitle"),
    modalReferenceBanner: $("modal-reference-banner"),
    modalFactsGrid: $("modal-facts-grid"),
    modalConsistMeta: $("modal-consist-meta"),
    modalConsistType: $("modal-consist-type"),
    modalZkaNotice: $("modal-zka-notice"),
    modalZkaTitle: $("modal-zka-title"),
    modalZkaDesc: $("modal-zka-desc"),
    consistSvgWrap: $("consist-svg-wrap"),
    consistLegend: $("consist-legend"),
    modalConsistDisclaimer: $("modal-consist-disclaimer"),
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

  /* ---------- Carrier badges & classification ---------- */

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

  function isZkaCorridorItem(item) {
    const nameNorm = normalizeSearch(item.trainName);
    const numNorm = normalizeSearch(item.trainNumber);
    const stationNorm = normalizeSearch(item.stationName);
    if (nameNorm.includes("wetlina") || nameNorm.includes("bieszczady")) {
      return true;
    }
    if (numNorm.includes("wetlina") || numNorm.includes("bieszczady")) {
      return true;
    }
    if (stationNorm.includes("krosno") || stationNorm.includes("jaslo")) {
      return true;
    }
    return false;
  }

  function buildDisplayItems(doc) {
    if (Array.isArray(doc.trains) && doc.trains.length > 0) {
      return doc.trains
        .map((train, idx) => {
          const status = classifyTrainCourse(train);
          const carriers = normalizeCarriersList(train.carriers, train.carrier_code);
          const numberFallback = safeText(train.train_name, "Kurs bez numeru");
          return {
            kind: "train",
            isReference: false,
            key: safeText(train.course_id, `course-${idx}`),
            routeKey: safeText(train.route_key, ""),
            trainNumber: safeText(train.train_number, numberFallback),
            trainName: safeText(train.train_name, ""),
            carrierCode: carriers[0] || "",
            carriers,
            stationName: safeText(train.station_name, "Stacja nieznana"),
            delayMinutes: numOrNull(train.delay_minutes),
            meanDelayMinutes: numOrNull(train.delay_minutes),
            uniqueCourses: 1,
            delayedCourses: status.severity === 2 ? 1 : 0,
            cancelledCourses: status.severity === 3 ? 1 : 0,
            snapshotsCount: intOr(train.snapshots_count, 1),
            lastRecordedAt: safeText(train.last_recorded_at, ""),
            rawStatus: safeText(train.status, ""),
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
      .map((route, idx) => {
        const status = classifyRoute(route);
        const carriers = normalizeCarriersList(route.carriers, route.carrier_code);
        const stationName = safeText(route.station_name, "Stacja monitorowana");
        return {
          kind: "route",
          isReference: false,
          key: safeText(route.route_key, `route-${idx}`),
          routeKey: safeText(route.route_key, ""),
          trainNumber: stationName,
          trainName: "",
          carrierCode: carriers[0] || "",
          carriers,
          stationName,
          delayMinutes: numOrNull(route.max_delay_minutes),
          meanDelayMinutes: numOrNull(route.mean_delay_minutes),
          uniqueCourses: intOr(route.unique_courses),
          delayedCourses: intOr(route.delayed_courses),
          cancelledCourses: intOr(route.cancelled_courses),
          snapshotsCount: intOr(route.total_snapshots),
          lastRecordedAt: safeText(route.last_recorded_at, ""),
          rawStatus: safeText(route.latest_status, ""),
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
        return a.stationName.localeCompare(b.stationName, "pl");
      });
  }

  /* ---------- Consist resolver ---------- */

  function resolveConsist(item) {
    const fullName = normalizeSearch(`${item.trainNumber} ${item.trainName}`);
    const carrierUpper = safeText(item.carrierCode, "").toUpperCase();
    const zkaRelevant = isZkaCorridorItem(item);

    if (fullName.includes("wetlina")) {
      return CONSIST_CATALOG.wetlina;
    }
    if (fullName.includes("bieszczady")) {
      if (carrierUpper === "PR" || fullName.includes("reg")) {
        return CONSIST_CATALOG.bieszczady_pr;
      }
      return CONSIST_CATALOG.bieszczady_ic;
    }
    if (fullName.includes("malinowski") || /\b(1300|3100)\b/.test(fullName)) {
      return CONSIST_CATALOG.malinowski;
    }
    if (carrierUpper === "KMŁ" || carrierUpper === "KML" || fullName.includes("ska")) {
      return CONSIST_CATALOG.kml_ska;
    }

    if (carrierUpper === "IC") {
      return {
        id: "fallback_ic",
        isCatalogMatch: false,
        title: `Schemat zastępczy — ${item.trainNumber}`,
        corridor: zkaRelevant
          ? "Korytarz podkarpacki (Kraków–Krosno + ZKA → Zagórz)"
          : `Stacja pomiaru: ${item.stationName}`,
        tractionLabel: zkaRelevant
          ? "Schemat orientacyjny IC (lokomotywa + wagony + ZKA)"
          : "Schemat orientacyjny IC (lokomotywa elektryczna + wagony)",
        hasZka: zkaRelevant,
        zkaTitle: "Odcinek ZKA: Krosno → Zagórz",
        zkaDescription:
          "Dla relacji kierujących się za Krosno w stronę Zagórza może obowiązywać ZKA.",
        vehicles: [
          {
            kind: "loco",
            traction: zkaRelevant ? "diesel" : "electric",
            code: zkaRelevant ? "SU160" : "EP07",
            label: zkaRelevant ? "Lok. spalinowa" : "Lok. elektryczna",
            cls: "LOK",
            amenities: [],
          },
          {
            kind: "coach",
            code: "Wagon 1",
            label: "1 kl.",
            cls: "1",
            amenities: ["ac", "power"],
          },
          {
            kind: "coach",
            code: "Wagon 2",
            label: "2 kl. · rowery",
            cls: "2",
            amenities: ["ac", "bike", "wheelchair"],
          },
          {
            kind: "coach",
            code: "Wagon 3",
            label: "2 kl.",
            cls: "2",
            amenities: ["ac", "power"],
          },
          {
            kind: "coach",
            code: "Wagon 4",
            label: "2 kl.",
            cls: "2",
            amenities: ["power"],
          },
        ],
      };
    }

    if (carrierUpper === "PR" || fullName.includes("reg")) {
      return {
        id: "fallback_pr",
        isCatalogMatch: false,
        title: `Schemat zastępczy — ${item.trainNumber}`,
        corridor: zkaRelevant
          ? "Odcinek Podkarpacie / Krosno (+ ZKA → Zagórz)"
          : `Stacja pomiaru: ${item.stationName}`,
        tractionLabel: zkaRelevant
          ? "Schemat orientacyjny POLREGIO (szynobus + ZKA)"
          : "Schemat orientacyjny POLREGIO (jednostka regionalna)",
        hasZka: zkaRelevant,
        zkaTitle: "Odcinek ZKA: Krosno → Zagórz",
        zkaDescription:
          "Na linii 108 na odcinku Krosno – Zagórz może obowiązywać zastępcza komunikacja autobusowa.",
        vehicles: zkaRelevant
          ? [
              {
                kind: "dmu-head",
                traction: "diesel",
                code: "Człon A",
                label: "2 kl. · rowery",
                cls: "2",
                amenities: ["ac", "bike", "wheelchair"],
              },
              {
                kind: "dmu-tail",
                traction: "diesel",
                code: "Człon B",
                label: "2 kl.",
                cls: "2",
                amenities: ["ac", "power"],
              },
            ]
          : [
              {
                kind: "emu-head",
                traction: "electric",
                code: "Człon A",
                label: "2 kl. · PRN",
                cls: "2",
                amenities: ["ac", "wheelchair"],
              },
              {
                kind: "emu-mid",
                traction: "electric",
                code: "Człon B",
                label: "2 kl. · rowery",
                cls: "2",
                amenities: ["ac", "bike", "power"],
              },
              {
                kind: "emu-tail",
                traction: "electric",
                code: "Człon C",
                label: "2 kl.",
                cls: "2",
                amenities: ["ac", "power"],
              },
            ],
      };
    }

    return {
      id: "fallback_generic",
      isCatalogMatch: false,
      title: `Schemat zastępczy — ${item.trainNumber}`,
      corridor: `Stacja pomiaru: ${item.stationName}`,
      tractionLabel: "Schemat ogólny (brak dedykowanego wpisu w katalogu)",
      hasZka: zkaRelevant,
      zkaTitle: "Odcinek ZKA: Krosno → Zagórz",
      zkaDescription:
        "Pociąg obserwowany na korytarzu jasielsko-krośnieńskim — możliwy odcinek ZKA Krosno → Zagórz.",
      vehicles: [
        {
          kind: "emu-head",
          traction: "electric",
          code: "Człon 1",
          label: "2 kl.",
          cls: "2",
          amenities: ["ac", "wheelchair"],
        },
        {
          kind: "emu-mid",
          traction: "electric",
          code: "Człon 2",
          label: "2 kl.",
          cls: "2",
          amenities: ["ac", "bike"],
        },
        {
          kind: "emu-tail",
          traction: "electric",
          code: "Człon 3",
          label: "2 kl.",
          cls: "2",
          amenities: ["ac"],
        },
      ],
    };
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
      : "Dane z lokalnej bazy LIVE (wszyscy przewoźnicy na monitorowanych stacjach).";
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

    els.kpiRuns.textContent = fmtInt(unique);
    els.kpiRuns.className = "kpi-card__value " + (unique === 0 ? "tone-muted" : "");
    els.kpiRunsSub.textContent =
      `w tym odwołane: ${cancelled} · zapisów w bazie: ${snapshots}`;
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

  /* ---------- Corner Schematic SVG Map ---------- */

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
    const svg = svgEl("svg", {
      viewBox: `0 0 ${W} ${H}`,
      role: "img",
      "aria-label": "Schematyczna mapa monitorowanych stacji i aktywności pociągów",
    });

    // Subtle schematic grid backdrop
    for (let x = 24; x < W; x += 36) {
      svg.appendChild(svgEl("line", { x1: x, y1: 8, x2: x, y2: H - 8, stroke: "#101927", "stroke-width": 1 }));
    }
    for (let y = 24; y < H; y += 36) {
      svg.appendChild(svgEl("line", { x1: 8, y1: y, x2: W - 8, y2: y, stroke: "#101927", "stroke-width": 1 }));
    }

    // Schematic rail trunk lines
    svg.appendChild(svgEl("path", {
      class: "map-line",
      d: "M 132 34 L 132 92 L 92 136",
    }));
    svg.appendChild(svgEl("path", {
      class: "map-line",
      d: "M 92 136 L 184 136 L 306 112",
    }));
    svg.appendChild(svgEl("path", {
      class: "map-line map-line--podkarpacie",
      d: "M 184 136 L 214 184 L 274 196",
    }));
    svg.appendChild(svgEl("path", {
      class: "map-line--zka",
      d: "M 274 196 L 344 196",
    }));

    // Corridor technical labels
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

    // Group observed trains by station name for approximate node activity markers
    const trainsByStation = new Map();
    for (const item of state.items) {
      if (item.kind !== "train") {
        continue;
      }
      const key = normalizeSearch(item.stationName);
      if (!trainsByStation.has(key)) {
        trainsByStation.set(key, []);
      }
      trainsByStation.get(key).push(item);
    }

    let activeStationsCount = 0;

    for (const node of MAP_NODES) {
      const route = node.monitored ? matchNodeRoute(doc, node) : null;
      const stationTrains = trainsByStation.get(normalizeSearch(node.stationName)) || [];
      const routeStatus = route ? classifyRoute(route) : { label: "ZKA", tone: "muted", severity: 0 };
      const coursesCount = route ? intOr(route.unique_courses) : 0;
      if (coursesCount > 0) {
        activeStationsCount += 1;
      }

      const isSelected = Boolean(state.stationFilter) &&
        normalizeSearch(state.stationFilter) === normalizeSearch(node.stationName);

      const g = svgEl("g", {
        class: "map-node" + (isSelected ? " map-node--selected" : ""),
      });

      if (node.monitored) {
        g.setAttribute("tabindex", "0");
        g.setAttribute("role", "button");
        g.setAttribute(
          "aria-label",
          `Stacja ${node.stationName}: ${coursesCount} kursów (${routeStatus.label}). Kliknij, aby filtrować.`
        );
        const toggleFilter = () => {
          state.stationFilter = isSelected ? "" : node.stationName;
          els.stationFilter.value = state.stationFilter;
          renderSchematicMap(doc);
          renderStationsSummary(doc);
          renderItems();
        };
        g.addEventListener("click", toggleFilter);
        g.addEventListener("keydown", (ev) => {
          if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            toggleFilter();
          }
        });
      }

      const color = node.monitored ? statusColor(routeStatus.tone) : "#fb923c";

      if (node.monitored) {
        g.appendChild(svgEl("circle", {
          class: "map-node__hit",
          cx: node.x,
          cy: node.y,
          r: 16,
          fill: "transparent",
        }));
      }

      if (isSelected) {
        g.appendChild(svgEl("rect", {
          x: node.x - 11,
          y: node.y - 11,
          width: 22,
          height: 22,
          fill: "rgba(255, 179, 0, 0.16)",
          stroke: "#ffb300",
          "stroke-width": 2,
        }));
      } else if (coursesCount > 0) {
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

      const title = svgEl("title");
      if (!node.monitored) {
        title.textContent = "Zagórz — punkt docelowy odcinka ZKA (Krosno → Zagórz)";
      } else if (stationTrains.length > 0) {
        const summary = stationTrains
          .slice(0, 4)
          .map((t) => `${t.trainNumber} (${t.status.label}${t.delayMinutes !== null ? ` +${t.delayMinutes}m` : ""})`)
          .join(", ");
        title.textContent = `${node.stationName}: ${coursesCount} kursów — ${summary}`;
      } else {
        title.textContent = `${node.stationName}: ${coursesCount} kursów (${routeStatus.label})`;
      }
      g.appendChild(title);

      svg.appendChild(g);

      // Approximate active train indicator pill near station (separate group so node bbox stays centered on station)
      if (node.monitored && stationTrains.length > 0) {
        const lead = stationTrains[0];
        const shortDelay = lead.status.severity === 3
          ? "ODW."
          : lead.delayMinutes !== null
            ? `+${Math.trunc(lead.delayMinutes)}m`
            : "OK";
        const extra = stationTrains.length > 1 ? ` (+${stationTrains.length - 1})` : "";
        const pillText = `${lead.trainNumber.slice(0, 10)} ${shortDelay}${extra}`;
        const pillW = Math.min(132, Math.max(66, pillText.length * 5.2 + 12));
        const px = Math.max(6, Math.min(W - pillW - 6, node.x + node.pillOffsetX));
        const py = Math.max(6, Math.min(H - 22, node.y + node.pillOffsetY));

        const pill = svgEl("g", { class: "map-train-pill" });
        pill.appendChild(svgEl("rect", {
          x: px,
          y: py,
          width: pillW,
          height: 16,
          fill: "#070b12",
          stroke: statusColor(lead.status.tone),
        }));
        const pt = svgEl("text", {
          x: px + 5,
          y: py + 11,
          fill: statusColor(lead.status.tone),
        });
        pt.textContent = pillText;
        pill.appendChild(pt);
        svg.appendChild(pill);
      }
    }

    els.networkMap.replaceChildren(svg);
    els.mapResetBtn.hidden = !state.stationFilter;
    if (activeStationsCount === 0) {
      els.mapCaption.textContent =
        "Brak aktywnych odczytów na stacjach dla tej daty — mapa pokazuje schemat sieci monitorowanej i odcinek ZKA.";
    } else if (state.stationFilter) {
      els.mapCaption.textContent =
        `Aktywny filtr mapy: ${state.stationFilter}. Kliknij węzeł ponownie lub „Wszystkie stacje”, aby wyczyścić.`;
    } else {
      els.mapCaption.textContent =
        `Aktywne węzły: ${activeStationsCount}/6. Pozycje pociągów są orientacyjne (z ostatnich odczytów stacyjnych). Kliknij węzeł, aby filtrować.`;
    }
  }

  /* ---------- Stations strip, carrier filter & departure board ---------- */

  function renderStationsSummary(doc) {
    const strip = document.createDocumentFragment();
    const selectFrag = document.createDocumentFragment();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "Wszystkie stacje";
    selectFrag.appendChild(allOpt);

    const seenStations = new Set();
    for (const route of doc.routes) {
      const station = safeText(route.station_name, "Stacja");
      const courses = intOr(route.unique_courses);
      const carriers = normalizeCarriersList(route.carriers, route.carrier_code);
      const isActive = state.stationFilter === station;

      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "station-chip" + (isActive ? " station-chip--active" : "");
      chip.setAttribute("aria-pressed", isActive ? "true" : "false");
      const label = document.createTextNode(`${station}: `);
      const count = document.createElement("strong");
      count.textContent = String(courses);
      chip.append(label, count, createCarrierBadgesGroup(carriers));
      chip.addEventListener("click", () => {
        state.stationFilter = isActive ? "" : station;
        els.stationFilter.value = state.stationFilter;
        renderSchematicMap(doc);
        renderStationsSummary(doc);
        renderItems();
      });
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

  function populateCarrierFilter() {
    const carriersSet = new Set();
    for (const item of state.items) {
      for (const c of item.carriers) {
        carriersSet.add(c);
      }
    }
    const sorted = Array.from(carriersSet).sort((a, b) => a.localeCompare(b, "pl"));
    const frag = document.createDocumentFragment();
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.textContent = "Wszyscy przewoźnicy";
    frag.appendChild(allOpt);
    for (const c of sorted) {
      const opt = document.createElement("option");
      opt.value = c;
      opt.textContent = `Przewoźnik: ${c}`;
      frag.appendChild(opt);
    }
    els.carrierFilter.replaceChildren(frag);
    if (state.carrierFilter && !carriersSet.has(state.carrierFilter)) {
      state.carrierFilter = "";
    }
    els.carrierFilter.value = state.carrierFilter;
  }

  function renderItems() {
    const all = state.items;
    const queryNorm = normalizeSearch(state.searchQuery);
    const filtered = all.filter((item) => {
      if (state.problemOnly && item.status.severity < 2) {
        return false;
      }
      if (state.stationFilter && item.stationName !== state.stationFilter) {
        return false;
      }
      if (state.carrierFilter && !item.carriers.includes(state.carrierFilter)) {
        return false;
      }
      if (queryNorm) {
        const hay = normalizeSearch(
          `${item.trainNumber} ${item.trainName} ${item.stationName} ${item.carriers.join(" ")}`
        );
        if (!hay.includes(queryNorm)) {
          return false;
        }
      }
      return true;
    });

    const unitLabel = all.length > 0 && all[0].kind === "train" ? "kursów" : "stacji";
    els.routesCount.textContent = `${filtered.length} / ${all.length} ${unitLabel}`;

    if (filtered.length === 0) {
      const li = document.createElement("li");
      li.className = "board-empty";
      li.textContent = all.length === 0
        ? "Brak obserwowanych pociągów w bazie dla tej daty."
        : "Brak pociągów spełniających wybrane filtry.";
      els.routesList.replaceChildren(li);
      return;
    }

    const scale = Math.max(15, ...filtered.map((item) => item.delayMinutes ?? 0));
    const fragment = document.createDocumentFragment();

    for (const item of filtered) {
      const li = document.createElement("li");
      li.className = `board-row board-row--${item.status.tone}`;

      // Column 1: Carrier badge(s)
      const colCarrier = document.createElement("div");
      colCarrier.className = "board-row__carrier";
      colCarrier.appendChild(createCarrierBadgesGroup(item.carriers));

      // Column 2: Train number, name, ZKA indicator
      const colTrain = document.createElement("div");
      colTrain.className = "board-row__train";
      const trainLine = document.createElement("div");
      trainLine.className = "board-row__train-line";

      const numEl = document.createElement("span");
      numEl.className = "board-row__number";
      numEl.textContent = item.trainNumber;
      trainLine.appendChild(numEl);

      if (item.trainName) {
        const nameEl = document.createElement("span");
        nameEl.className = "board-row__name";
        nameEl.textContent = `„${item.trainName}”`;
        trainLine.appendChild(nameEl);
      }
      colTrain.appendChild(trainLine);

      const tagsWrap = document.createElement("div");
      tagsWrap.className = "board-row__tags";
      if (isZkaCorridorItem(item)) {
        const zkaTag = document.createElement("span");
        zkaTag.className = "mini-tag mini-tag--zka";
        zkaTag.textContent = "ZKA: Krosno → Zagórz";
        tagsWrap.appendChild(zkaTag);
      }
      const snapTag = document.createElement("span");
      snapTag.className = "mini-tag";
      snapTag.textContent = item.kind === "train"
        ? `Zapisów: ${item.snapshotsCount}`
        : `Kursy: ${item.uniqueCourses} · Odwoł.: ${item.cancelledCourses}`;
      tagsWrap.appendChild(snapTag);
      colTrain.appendChild(tagsWrap);

      // Column 3: Station
      const colStation = document.createElement("div");
      colStation.className = "board-row__station";
      const stName = document.createElement("span");
      stName.className = "board-row__station-name";
      stName.textContent = item.stationName;
      const stMeta = document.createElement("span");
      stMeta.className = "board-row__station-meta";
      stMeta.textContent = item.lastRecordedAt
        ? `Ostatni odczyt: ${formatShortTime(item.lastRecordedAt)}`
        : "Brak znacznika czasu";
      colStation.append(stName, stMeta);

      // Column 4: Status & Delay bar
      const colStatus = document.createElement("div");
      colStatus.className = "board-row__status";
      const statusTop = document.createElement("div");
      statusTop.className = "board-row__status-top";

      const statusTag = document.createElement("span");
      statusTag.className = `status-tag status-tag--${item.status.tone}`;
      statusTag.textContent = item.status.label;

      const delayText = document.createElement("span");
      delayText.className = "board-row__delay-text";
      if (item.status.severity === 3) {
        delayText.textContent = "Odwołany";
      } else if (item.uniqueCourses === 0) {
        delayText.textContent = "Brak zapisów";
      } else if (item.delayMinutes === null) {
        delayText.textContent = "—";
      } else {
        delayText.textContent = item.kind === "train"
          ? `+${Math.trunc(item.delayMinutes)} min`
          : `maks. +${Math.trunc(item.delayMinutes)} min`;
      }
      statusTop.append(statusTag, delayText);

      const bar = document.createElement("div");
      bar.className = "delay-bar";
      const fill = document.createElement("div");
      fill.className = `delay-bar__fill delay-bar__fill--${item.status.tone}`;
      const widthPct = item.uniqueCourses === 0
        ? 0
        : item.status.severity === 3 && (item.delayMinutes ?? 0) === 0
          ? 100
          : Math.min(
              100,
              Math.max(
                (item.delayMinutes ?? 0) > 0 ? 10 : 4,
                Math.round(((item.delayMinutes ?? 0) / scale) * 100)
              )
            );
      fill.style.width = `${widthPct}%`;
      bar.appendChild(fill);
      colStatus.append(statusTop, bar);

      // Column 5: Action button "Szczegóły"
      const colAction = document.createElement("div");
      colAction.className = "board-row__action";
      const detailsBtn = document.createElement("button");
      detailsBtn.type = "button";
      detailsBtn.className = "btn btn--details";
      detailsBtn.textContent = "Szczegóły";
      detailsBtn.setAttribute(
        "aria-label",
        `Szczegóły kursu ${item.trainNumber}${item.trainName ? ` ${item.trainName}` : ""}`
      );
      detailsBtn.addEventListener("click", () => openDetailsModal(item));
      colAction.appendChild(detailsBtn);

      li.append(colCarrier, colTrain, colStation, colStatus, colAction);
      fragment.appendChild(li);
    }

    els.routesList.replaceChildren(fragment);
  }

  /* ---------- SVG Amenity Icons & Train Consist Visualization ---------- */

  function drawAmenityIcon(code, x, y, size = 14) {
    const g = svgEl("g", { transform: `translate(${x}, ${y})` });
    const title = svgEl("title");
    title.textContent = (AMENITY_META[code] || { label: code }).label;
    g.appendChild(title);

    g.appendChild(svgEl("rect", {
      x: 0,
      y: 0,
      width: size,
      height: size,
      fill: "#0c1524",
      stroke: "#3b5270",
      "stroke-width": 1,
    }));

    const stroke = "#e2e8f0";
    if (code === "ac") {
      // Crisp snowflake cross
      g.appendChild(svgEl("line", { x1: 7, y1: 2.5, x2: 7, y2: 11.5, stroke: "#38bdf8", "stroke-width": 1.3 }));
      g.appendChild(svgEl("line", { x1: 2.5, y1: 7, x2: 11.5, y2: 7, stroke: "#38bdf8", "stroke-width": 1.3 }));
      g.appendChild(svgEl("line", { x1: 4, y1: 4, x2: 10, y2: 10, stroke: "#38bdf8", "stroke-width": 1.1 }));
      g.appendChild(svgEl("line", { x1: 10, y1: 4, x2: 4, y2: 10, stroke: "#38bdf8", "stroke-width": 1.1 }));
    } else if (code === "wifi") {
      g.appendChild(svgEl("path", { d: "M 3 6.2 A 5.6 5.6 0 0 1 11 6.2", fill: "none", stroke: "#4ade80", "stroke-width": 1.3 }));
      g.appendChild(svgEl("path", { d: "M 4.7 8.4 A 3.2 3.2 0 0 1 9.3 8.4", fill: "none", stroke: "#4ade80", "stroke-width": 1.3 }));
      g.appendChild(svgEl("circle", { cx: 7, cy: 10.6, r: 1.1, fill: "#4ade80" }));
    } else if (code === "power") {
      g.appendChild(svgEl("polygon", {
        points: "8,2 4,7.6 7.1,7.6 6,12 10.2,6.4 7.2,6.4",
        fill: "#ffb300",
      }));
    } else if (code === "bike") {
      g.appendChild(svgEl("circle", { cx: 4.1, cy: 9.8, r: 2, fill: "none", stroke: "#fb923c", "stroke-width": 1.2 }));
      g.appendChild(svgEl("circle", { cx: 10, cy: 9.8, r: 2, fill: "none", stroke: "#fb923c", "stroke-width": 1.2 }));
      g.appendChild(svgEl("path", { d: "M 4.1 9.8 L 6.7 6.2 L 9.5 6.2 L 10 9.8 M 6.7 6.2 L 5.8 4.2", fill: "none", stroke: "#fb923c", "stroke-width": 1.1 }));
    } else if (code === "wheelchair") {
      g.appendChild(svgEl("circle", { cx: 6.2, cy: 3.6, r: 1.1, fill: "#38bdf8" }));
      g.appendChild(svgEl("path", { d: "M 6.2 5.2 L 6.2 8.2 L 9.4 8.2 L 10.5 10.8", fill: "none", stroke: "#38bdf8", "stroke-width": 1.2 }));
      g.appendChild(svgEl("path", { d: "M 4.2 7.5 A 2.6 2.6 0 1 0 8.2 10.6", fill: "none", stroke: "#38bdf8", "stroke-width": 1.2 }));
    } else if (code === "bar") {
      g.appendChild(svgEl("rect", { x: 3.5, y: 4.5, width: 5.5, height: 5.5, fill: "none", stroke: "#f87171", "stroke-width": 1.2 }));
      g.appendChild(svgEl("path", { d: "M 9 5.5 L 11 5.5 L 11 8.5 L 9 8.5", fill: "none", stroke: "#f87171", "stroke-width": 1.1 }));
      g.appendChild(svgEl("line", { x1: 3, y1: 11.2, x2: 10.5, y2: 11.2, stroke: "#f87171", "stroke-width": 1.2 }));
    } else if (code === "quiet") {
      g.appendChild(svgEl("polygon", { points: "3,5.8 5.2,5.8 7.5,3.8 7.5,10.2 5.2,8.2 3,8.2", fill: "#cbd5e1" }));
      g.appendChild(svgEl("line", { x1: 9.2, y1: 4.8, x2: 11.8, y2: 9.2, stroke: "#ff4d5e", "stroke-width": 1.3 }));
      g.appendChild(svgEl("line", { x1: 11.8, y1: 4.8, x2: 9.2, y2: 9.2, stroke: "#ff4d5e", "stroke-width": 1.3 }));
    } else {
      g.appendChild(svgEl("circle", { cx: 7, cy: 7, r: 2.5, fill: stroke }));
    }

    return g;
  }

  function classStripeColor(cls) {
    if (cls === "1") {
      return "#ffb300";
    }
    if (cls === "BAR") {
      return "#ef4444";
    }
    if (cls === "1/2") {
      return "#f59e0b";
    }
    if (cls === "LOK") {
      return "#38bdf8";
    }
    return "#38bdf8";
  }

  function renderConsistSvg(consist, carrierCode) {
    const vehicles = consist.vehicles || [];
    const CAR_W = 148;
    const LOCO_W = 138;
    const GAP = 12;
    const PAD_L = 24;
    const ZKA_SECTION_W = consist.hasZka ? 235 : 0;

    let railEndX = PAD_L;
    for (let i = 0; i < vehicles.length; i += 1) {
      railEndX += (vehicles[i].kind === "loco" ? LOCO_W : CAR_W) + (i < vehicles.length - 1 ? GAP : 0);
    }
    railEndX += 24;

    const totalW = Math.max(540, railEndX + ZKA_SECTION_W + 24);
    const H = 204;
    const RAIL_Y = 148;

    const svg = svgEl("svg", {
      width: totalW,
      height: H,
      viewBox: `0 0 ${totalW} ${H}`,
      role: "img",
      "aria-label": `Schemat składu pociągu: ${consist.title}`,
    });

    // Direction header
    const dirText = svgEl("text", {
      x: PAD_L,
      y: 20,
      fill: "#93a4bc",
      "font-family": "var(--font-mono)",
      "font-size": 10,
      "font-weight": 700,
    });
    dirText.textContent = "← KIERUNEK JAZDY SKŁADU";
    svg.appendChild(dirText);

    // Track ballast & sleepers
    svg.appendChild(svgEl("rect", {
      x: 8,
      y: RAIL_Y + 4,
      width: railEndX - 8,
      height: 14,
      fill: "#111926",
    }));
    for (let sx = 14; sx < railEndX - 6; sx += 16) {
      svg.appendChild(svgEl("rect", {
        x: sx,
        y: RAIL_Y + 2,
        width: 5,
        height: 12,
        fill: "#263449",
      }));
    }
    svg.appendChild(svgEl("line", {
      x1: 8,
      y1: RAIL_Y,
      x2: railEndX,
      y2: RAIL_Y,
      stroke: "#94a3b8",
      "stroke-width": 2.5,
    }));
    svg.appendChild(svgEl("line", {
      x1: 8,
      y1: RAIL_Y + 6,
      x2: railEndX,
      y2: RAIL_Y + 6,
      stroke: "#475569",
      "stroke-width": 1.5,
    }));

    // Draw each vehicle
    let x = PAD_L;
    vehicles.forEach((v, idx) => {
      const w = v.kind === "loco" ? LOCO_W : CAR_W;
      const bodyTop = 62;
      const bodyH = 72;
      const stripe = classStripeColor(v.cls);
      const isLoco = v.kind === "loco";
      const isElectricRoof = v.traction === "electric" && (isLoco || v.kind === "emu-mid" || v.kind === "emu-head");
      const isDieselRoof = v.traction === "diesel" && (isLoco || v.kind === "dmu-head" || v.kind === "dmu-tail");

      const vg = svgEl("g");
      const vTitle = svgEl("title");
      vTitle.textContent = `${v.code} (${v.label})`;
      vg.appendChild(vTitle);

      // Coupler to next vehicle
      if (idx < vehicles.length - 1) {
        vg.appendChild(svgEl("rect", {
          x: x + w,
          y: bodyTop + 48,
          width: GAP,
          height: 6,
          fill: "#475569",
        }));
        if (!isLoco && vehicles[idx + 1].kind !== "loco") {
          vg.appendChild(svgEl("rect", {
            x: x + w + 2,
            y: bodyTop + 10,
            width: GAP - 4,
            height: 44,
            fill: "#1e293b",
            stroke: "#334155",
            "stroke-width": 1,
          }));
        }
      }

      // Roof equipment: pantograph (electric) or exhaust/AC pod (diesel)
      if (isElectricRoof && (isLoco || idx === 1 || (vehicles.length === 1 && idx === 0))) {
        const px = x + w / 2;
        vg.appendChild(svgEl("path", {
          d: `M ${px - 18} ${bodyTop} L ${px - 6} ${bodyTop - 16} L ${px + 12} ${bodyTop - 16} L ${px + 2} ${bodyTop}`,
          fill: "none",
          stroke: "#ffb300",
          "stroke-width": 2,
        }));
        vg.appendChild(svgEl("line", {
          x1: px - 14,
          y1: bodyTop - 18,
          x2: px + 20,
          y2: bodyTop - 18,
          stroke: "#ffd166",
          "stroke-width": 2.4,
        }));
      } else if (isDieselRoof) {
        vg.appendChild(svgEl("rect", {
          x: x + 28,
          y: bodyTop - 8,
          width: 34,
          height: 8,
          fill: "#334155",
          stroke: "#64748b",
          "stroke-width": 1,
        }));
        vg.appendChild(svgEl("rect", {
          x: x + 76,
          y: bodyTop - 6,
          width: 14,
          height: 6,
          fill: "#475569",
        }));
      } else {
        // Roof AC unit
        vg.appendChild(svgEl("rect", {
          x: x + w / 2 - 22,
          y: bodyTop - 5,
          width: 44,
          height: 5,
          fill: "#263449",
          stroke: "#475569",
          "stroke-width": 1,
        }));
      }

      // Main chassis body
      const isHead = v.kind === "emu-head" || v.kind === "dmu-head";
      const isTail = v.kind === "emu-tail" || v.kind === "dmu-tail";
      if (isHead) {
        vg.appendChild(svgEl("polygon", {
          points: `${x + 18},${bodyTop} ${x + w},${bodyTop} ${x + w},${bodyTop + bodyH} ${x},${bodyTop + bodyH} ${x},${bodyTop + 28}`,
          fill: "#162234",
          stroke: "#5e7a9e",
          "stroke-width": 2,
        }));
      } else if (isTail) {
        vg.appendChild(svgEl("polygon", {
          points: `${x},${bodyTop} ${x + w - 18},${bodyTop} ${x + w},${bodyTop + 28} ${x + w},${bodyTop + bodyH} ${x},${bodyTop + bodyH}`,
          fill: "#162234",
          stroke: "#5e7a9e",
          "stroke-width": 2,
        }));
      } else if (isLoco) {
        vg.appendChild(svgEl("polygon", {
          points: `${x + 12},${bodyTop} ${x + w - 12},${bodyTop} ${x + w},${bodyTop + 20} ${x + w},${bodyTop + bodyH} ${x},${bodyTop + bodyH} ${x},${bodyTop + 20}`,
          fill: "#1a283d",
          stroke: "#7dd3fc",
          "stroke-width": 2,
        }));
      } else {
        vg.appendChild(svgEl("rect", {
          x,
          y: bodyTop,
          width: w,
          height: bodyH,
          fill: "#131d2d",
          stroke: "#4b6484",
          "stroke-width": 2,
        }));
      }

      // Class top stripe
      vg.appendChild(svgEl("rect", {
        x: isHead ? x + 16 : isLoco ? x + 11 : x + 1,
        y: bodyTop + 1,
        width: isHead || isTail ? w - 17 : isLoco ? w - 22 : w - 2,
        height: 6,
        fill: stripe,
      }));
      if (v.cls === "1/2") {
        vg.appendChild(svgEl("rect", {
          x: x + w / 2,
          y: bodyTop + 1,
          width: w / 2 - 2,
          height: 6,
          fill: "#38bdf8",
        }));
      }

      // Windows / Locomotive details
      if (isLoco) {
        // Front & rear cab windows
        vg.appendChild(svgEl("rect", { x: x + 10, y: bodyTop + 15, width: 22, height: 16, fill: "#0b1220", stroke: "#38bdf8", "stroke-width": 1.2 }));
        vg.appendChild(svgEl("rect", { x: x + w - 32, y: bodyTop + 15, width: 22, height: 16, fill: "#0b1220", stroke: "#38bdf8", "stroke-width": 1.2 }));
        // Ventilation louvers in center
        for (let lx = x + 42; lx <= x + w - 46; lx += 8) {
          vg.appendChild(svgEl("line", {
            x1: lx,
            y1: bodyTop + 16,
            x2: lx,
            y2: bodyTop + 34,
            stroke: "#475569",
            "stroke-width": 2,
          }));
        }
        // Headlight
        vg.appendChild(svgEl("rect", { x: x + 2, y: bodyTop + 50, width: 5, height: 7, fill: "#ffd166" }));
        // Carrier code on loco side
        const locoCarrier = svgEl("text", {
          x: x + w / 2,
          y: bodyTop + 54,
          "text-anchor": "middle",
          fill: "#e2e8f0",
          "font-family": "var(--font-mono)",
          "font-size": 12,
          "font-weight": 800,
        });
        locoCarrier.textContent = `${carrierCode ? `${carrierCode} · ` : ""}${v.code}`;
        vg.appendChild(locoCarrier);
      } else {
        // Passenger windows
        const winStart = isHead ? x + 26 : x + 12;
        const winEnd = isTail ? x + w - 26 : x + w - 12;
        const winCount = 5;
        const slot = (winEnd - winStart) / winCount;
        for (let wi = 0; wi < winCount; wi += 1) {
          vg.appendChild(svgEl("rect", {
            x: winStart + wi * slot + 2,
            y: bodyTop + 14,
            width: Math.max(10, slot - 5),
            height: 18,
            fill: "#09101b",
            stroke: "#384f6e",
            "stroke-width": 1,
          }));
        }
        // Cab windshield for head/tail
        if (isHead) {
          vg.appendChild(svgEl("polygon", {
            points: `${x + 17},${bodyTop + 11} ${x + 23},${bodyTop + 11} ${x + 23},${bodyTop + 32} ${x + 4},${bodyTop + 32}`,
            fill: "#0b1220",
            stroke: "#38bdf8",
            "stroke-width": 1.2,
          }));
          vg.appendChild(svgEl("rect", { x: x + 2, y: bodyTop + 52, width: 5, height: 6, fill: "#ffd166" }));
        } else if (isTail) {
          vg.appendChild(svgEl("polygon", {
            points: `${x + w - 23},${bodyTop + 11} ${x + w - 17},${bodyTop + 11} ${x + w - 4},${bodyTop + 32} ${x + w - 23},${bodyTop + 32}`,
            fill: "#0b1220",
            stroke: "#38bdf8",
            "stroke-width": 1.2,
          }));
          vg.appendChild(svgEl("rect", { x: x + w - 7, y: bodyTop + 52, width: 5, height: 6, fill: "#ff4d5e" }));
        }

        // Class badge on body
        vg.appendChild(svgEl("rect", {
          x: x + 8,
          y: bodyTop + 39,
          width: 34,
          height: 16,
          fill: stripe,
        }));
        const clsText = svgEl("text", {
          x: x + 25,
          y: bodyTop + 51,
          "text-anchor": "middle",
          fill: v.cls === "BAR" ? "#ffffff" : "#05080d",
          "font-family": "var(--font-mono)",
          "font-size": 10,
          "font-weight": 800,
        });
        clsText.textContent = v.cls === "BAR" ? "BAR" : `${v.cls} KL`;
        vg.appendChild(clsText);

        // Amenity icons on lower body
        const ams = Array.isArray(v.amenities) ? v.amenities : [];
        ams.slice(0, 5).forEach((amCode, aIdx) => {
          vg.appendChild(drawAmenityIcon(amCode, x + 48 + aIdx * 17, bodyTop + 40, 14));
        });
      }

      // Bogies & wheels
      const wheelXs = [x + 26, x + 46, x + w - 46, x + w - 26];
      vg.appendChild(svgEl("rect", { x: x + 18, y: bodyTop + bodyH, width: 36, height: 6, fill: "#263449" }));
      vg.appendChild(svgEl("rect", { x: x + w - 54, y: bodyTop + bodyH, width: 36, height: 6, fill: "#263449" }));
      for (const wx of wheelXs) {
        vg.appendChild(svgEl("circle", {
          cx: wx,
          cy: RAIL_Y - 5,
          r: 6,
          fill: "#0f172a",
          stroke: "#94a3b8",
          "stroke-width": 2,
        }));
      }

      // Labels underneath rail
      const codeLabel = svgEl("text", {
        x: x + w / 2,
        y: RAIL_Y + 32,
        "text-anchor": "middle",
        fill: "#f8fafc",
        "font-family": "var(--font-mono)",
        "font-size": 11,
        "font-weight": 800,
      });
      codeLabel.textContent = v.code;
      vg.appendChild(codeLabel);

      const subLabel = svgEl("text", {
        x: x + w / 2,
        y: RAIL_Y + 46,
        "text-anchor": "middle",
        fill: "#93a4bc",
        "font-family": "var(--font-mono)",
        "font-size": 9.5,
      });
      subLabel.textContent = v.label;
      vg.appendChild(subLabel);

      svg.appendChild(vg);
      x += w + GAP;
    });

    // Optional ZKA Krosno -> Zagórz transfer & bus block
    if (consist.hasZka) {
      const stopX = railEndX;
      // Rail buffer stop at Krosno
      svg.appendChild(svgEl("line", { x1: stopX, y1: RAIL_Y - 14, x2: stopX, y2: RAIL_Y + 6, stroke: "#fb923c", "stroke-width": 3 }));
      svg.appendChild(svgEl("line", { x1: stopX - 6, y1: RAIL_Y - 14, x2: stopX + 2, y2: RAIL_Y - 14, stroke: "#fb923c", "stroke-width": 2.5 }));

      // Transfer arrow from Krosno to ZKA Bus
      const arrowStart = stopX + 10;
      const arrowEnd = stopX + 62;
      svg.appendChild(svgEl("line", {
        x1: arrowStart,
        y1: 102,
        x2: arrowEnd,
        y2: 102,
        stroke: "#fb923c",
        "stroke-width": 2.5,
        "stroke-dasharray": "5 4",
      }));
      svg.appendChild(svgEl("polygon", {
        points: `${arrowEnd},96 ${arrowEnd + 9},102 ${arrowEnd},108`,
        fill: "#fb923c",
      }));
      const trLabel = svgEl("text", {
        x: (arrowStart + arrowEnd) / 2,
        y: 88,
        "text-anchor": "middle",
        fill: "#fed7aa",
        "font-family": "var(--font-mono)",
        "font-size": 9,
        "font-weight": 800,
      });
      trLabel.textContent = "PRZESIADKA";
      svg.appendChild(trLabel);

      // Road line for ZKA bus
      const busX = stopX + 78;
      const busW = 148;
      svg.appendChild(svgEl("line", {
        x1: busX - 8,
        y1: RAIL_Y + 4,
        x2: busX + busW + 10,
        y2: RAIL_Y + 4,
        stroke: "#fb923c",
        "stroke-width": 2,
        "stroke-dasharray": "8 5",
      }));

      // Bus silhouette
      const busTop = 74;
      const busH = 60;
      svg.appendChild(svgEl("polygon", {
        points: `${busX},${busTop + 6} ${busX + busW - 12},${busTop + 6} ${busX + busW},${busTop + 22} ${busX + busW},${busTop + busH} ${busX},${busTop + busH}`,
        fill: "#2c180b",
        stroke: "#fb923c",
        "stroke-width": 2,
      }));
      // Roof AC pod
      svg.appendChild(svgEl("rect", {
        x: busX + 42,
        y: busTop,
        width: 48,
        height: 6,
        fill: "#7c2d12",
        stroke: "#fb923c",
        "stroke-width": 1,
      }));
      // Bus windows
      for (let bi = 0; bi < 4; bi += 1) {
        svg.appendChild(svgEl("rect", {
          x: busX + 10 + bi * 28,
          y: busTop + 14,
          width: 22,
          height: 19,
          fill: "#0c1118",
          stroke: "#fb923c",
          "stroke-width": 1,
        }));
      }
      // Front bus windshield
      svg.appendChild(svgEl("polygon", {
        points: `${busX + busW - 22},${busTop + 14} ${busX + busW - 11},${busTop + 14} ${busX + busW - 3},${busTop + 33} ${busX + busW - 22},${busTop + 33}`,
        fill: "#0c1118",
        stroke: "#ffd166",
        "stroke-width": 1.2,
      }));
      // ZKA side banner
      svg.appendChild(svgEl("rect", {
        x: busX + 10,
        y: busTop + 40,
        width: busW - 20,
        height: 15,
        fill: "#fb923c",
      }));
      const busBanner = svgEl("text", {
        x: busX + busW / 2,
        y: busTop + 51,
        "text-anchor": "middle",
        fill: "#05080d",
        "font-family": "var(--font-mono)",
        "font-size": 10,
        "font-weight": 800,
      });
      busBanner.textContent = "ZKA · KROSNO → ZAGÓRZ";
      svg.appendChild(busBanner);

      // Bus wheels
      for (const bwx of [busX + 30, busX + busW - 30]) {
        svg.appendChild(svgEl("circle", {
          cx: bwx,
          cy: RAIL_Y - 4,
          r: 8,
          fill: "#05080d",
          stroke: "#fb923c",
          "stroke-width": 2.4,
        }));
        svg.appendChild(svgEl("circle", { cx: bwx, cy: RAIL_Y - 4, r: 2.5, fill: "#fed7aa" }));
      }

      const zkaBottom = svgEl("text", {
        x: busX + busW / 2,
        y: RAIL_Y + 32,
        "text-anchor": "middle",
        fill: "#fed7aa",
        "font-family": "var(--font-mono)",
        "font-size": 11,
        "font-weight": 800,
      });
      zkaBottom.textContent = "Autobus ZKA";
      svg.appendChild(zkaBottom);

      const zkaBottomSub = svgEl("text", {
        x: busX + busW / 2,
        y: RAIL_Y + 46,
        "text-anchor": "middle",
        fill: "#fb923c",
        "font-family": "var(--font-mono)",
        "font-size": 9.5,
      });
      zkaBottomSub.textContent = "Krosno → Zagórz";
      svg.appendChild(zkaBottomSub);
    }

    els.consistSvgWrap.replaceChildren(svg);

    // Build amenity legend for amenities present in this consist
    const usedAmenities = new Set();
    for (const v of vehicles) {
      if (Array.isArray(v.amenities)) {
        for (const a of v.amenities) {
          usedAmenities.add(a);
        }
      }
    }
    const legendFrag = document.createDocumentFragment();
    for (const code of usedAmenities) {
      const meta = AMENITY_META[code];
      if (!meta) {
        continue;
      }
      const chip = document.createElement("span");
      chip.className = "legend-chip";
      const iconSvg = svgEl("svg", { width: 16, height: 16, viewBox: "0 0 14 14", "aria-hidden": "true" });
      iconSvg.appendChild(drawAmenityIcon(code, 0, 0, 14));
      const label = document.createElement("span");
      label.textContent = `${meta.short} — ${meta.label}`;
      chip.append(iconSvg, label);
      legendFrag.appendChild(chip);
    }
    if (consist.hasZka) {
      const zkaChip = document.createElement("span");
      zkaChip.className = "legend-chip";
      const dot = document.createElement("span");
      dot.className = "map-dot map-dot--zka";
      const label = document.createElement("span");
      label.textContent = "ZKA — Zastępcza Komunikacja Autobusowa (Krosno → Zagórz)";
      zkaChip.append(dot, label);
      legendFrag.appendChild(zkaChip);
    }
    els.consistLegend.replaceChildren(legendFrag);
  }

  /* ---------- Details Modal ---------- */

  function openDetailsModal(item, options = {}) {
    state.lastFocusedElement = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const doc = state.doc;
    const consist = options.forcedConsist || resolveConsist(item);

    // Header badges
    els.modalCarriers.replaceChildren(createCarrierBadgesGroup(item.carriers));
    els.modalStatusTag.className = `status-tag status-tag--${item.status.tone}`;
    els.modalStatusTag.textContent = item.status.label;

    if (item.isReference) {
      els.modalSourceTag.textContent = "PODGLĄD ORIENTACYJNY";
      els.modalSourceTag.hidden = false;
    } else if (doc) {
      els.modalSourceTag.textContent = doc.demo_mode ? "DANE DEMO" : "DANE LIVE";
      els.modalSourceTag.hidden = false;
    } else {
      els.modalSourceTag.hidden = true;
    }

    els.modalTitle.textContent = item.trainName
      ? `${item.trainNumber} „${item.trainName}”`
      : item.trainNumber;
    els.modalSubtitle.textContent = consist.corridor || `Stacja pomiaru: ${item.stationName}`;

    if (options.referenceMessage) {
      els.modalReferenceBanner.textContent = options.referenceMessage;
      els.modalReferenceBanner.hidden = false;
    } else {
      els.modalReferenceBanner.textContent = "";
      els.modalReferenceBanner.hidden = true;
    }

    // Daily monitor facts grid
    const operatingDate = doc ? safeText(doc.operating_date) : "—";
    const delayDisplay = item.isReference
      ? "brak kursu w bieżącym zrzucie"
      : item.status.severity === 3
        ? "Kurs odwołany"
        : item.delayMinutes === null
          ? "brak danych"
          : `+${Math.trunc(item.delayMinutes)} min`;

    const facts = [
      ["Dzień operacyjny", operatingDate],
      ["Stacja pomiaru", safeText(item.stationName)],
      ["Status kursu", item.status.label],
      ["Opóźnienie", delayDisplay],
      [
        "Przewoźnik",
        item.carriers.length > 0 ? item.carriers.join(", ") : EMPTY_CARRIER_LABEL,
      ],
      [
        "Zapisy / ostatni odczyt",
        item.isReference
          ? "—"
          : `${item.snapshotsCount} · ${item.lastRecordedAt ? formatTimestamp(item.lastRecordedAt) : "brak czasu"}`,
      ],
    ];

    const factsFrag = document.createDocumentFragment();
    for (const [k, v] of facts) {
      const cell = document.createElement("div");
      cell.className = "fact-cell";
      const dt = document.createElement("dt");
      dt.textContent = k;
      const dd = document.createElement("dd");
      dd.textContent = v;
      cell.append(dt, dd);
      factsFrag.appendChild(cell);
    }
    els.modalFactsGrid.replaceChildren(factsFrag);

    // Consist metadata + ZKA notice + SVG
    els.modalConsistMeta.textContent = consist.tractionLabel;
    els.modalConsistType.textContent = consist.isCatalogMatch
      ? "KATALOG ORIENTACYJNY"
      : "SCHEMAT ZASTĘPCZY";

    if (consist.hasZka) {
      els.modalZkaTitle.textContent = consist.zkaTitle || "Odcinek ZKA: Krosno → Zagórz";
      els.modalZkaDesc.textContent =
        consist.zkaDescription ||
        "Na odcinku Krosno – Zagórz może obowiązywać Zastępcza Komunikacja Autobusowa (ZKA).";
      els.modalZkaNotice.hidden = false;
    } else {
      els.modalZkaNotice.hidden = true;
    }

    renderConsistSvg(consist, item.carrierCode || consist.carrierDefault || "");

    els.modalConsistDisclaimer.textContent = item.isReference
      ? "Uwaga: powyższe zestawienie składu ma charakter orientacyjny (katalog poglądowy). " +
        "Dla tego pociągu nie zarejestrowano jeszcze kursu w bieżącym zrzucie monitora — " +
        "gdy kurs pojawi się w danych PKP PLK, w tym oknie wyświetli się jego bieżący status i opóźnienie."
      : "Uwaga: powyższe zestawienie składu (lokomotywa/jednostka, liczba i układ wagonów) ma charakter " +
        "orientacyjny — rzeczywista konfiguracja zależy od dyspozycji przewoźnika w danym dniu. " +
        "Dane o statusie i opóźnieniu pochodzą z monitora PKP PLK.";

    els.modal.hidden = false;
    document.body.classList.add("modal-open");
    els.modalCloseBtn.focus();
  }

  function closeDetailsModal() {
    if (els.modal.hidden) {
      return;
    }
    els.modal.hidden = true;
    document.body.classList.remove("modal-open");
    if (state.lastFocusedElement && typeof state.lastFocusedElement.focus === "function") {
      state.lastFocusedElement.focus();
    }
    state.lastFocusedElement = null;
  }

  function openFeaturedTrain(key) {
    const isWetlina = key === "wetlina";
    const catalog = isWetlina ? CONSIST_CATALOG.wetlina : CONSIST_CATALOG.bieszczady_ic;
    const token = isWetlina ? "wetlina" : "bieszczady";

    // Prefer exact IC match in live/demo courses first
    const exactMatch = state.items.find((item) => {
      const hay = normalizeSearch(`${item.trainNumber} ${item.trainName}`);
      return hay.includes(token) && item.carrierCode.toUpperCase() === "IC";
    });
    if (exactMatch) {
      openDetailsModal(exactMatch);
      return;
    }

    // Check if another carrier runs a train with that name (e.g. REG BIESZCZADY)
    const anyNameMatch = state.items.find((item) =>
      normalizeSearch(`${item.trainNumber} ${item.trainName}`).includes(token)
    );

    const referenceItem = {
      kind: "train",
      isReference: true,
      key: `ref-${key}`,
      routeKey: "ST-83501",
      trainNumber: catalog.numberDefault,
      trainName: "",
      carrierCode: catalog.carrierDefault,
      carriers: [catalog.carrierDefault],
      stationName: "Kraków Główny – Tarnów – Jasło – Krosno (+ ZKA Zagórz)",
      delayMinutes: null,
      meanDelayMinutes: null,
      uniqueCourses: 0,
      delayedCourses: 0,
      cancelledCourses: 0,
      snapshotsCount: 0,
      lastRecordedAt: "",
      status: { label: "BRAK KURSU W ZRZUCIE", tone: "muted", severity: 0 },
    };

    const extraNote = anyNameMatch
      ? ` W bieżącym zrzucie zarejestrowano natomiast kurs ${anyNameMatch.trainNumber} (${anyNameMatch.carrierCode || EMPTY_CARRIER_LABEL}) na stacji ${anyNameMatch.stationName} — możesz otworzyć go bezpośrednio z tablicy.`
      : "";

    openDetailsModal(referenceItem, {
      forcedConsist: catalog,
      referenceMessage:
        `Pociąg ${catalog.title} nie pojawił się w bieżącym zrzucie stats.json — ` +
        `wyświetlono podgląd orientacyjnego zestawienia składu wraz z odcinkiem ZKA Krosno → Zagórz.${extraNote}`,
    });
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
      state.items = buildDisplayItems(doc);

      renderTopBar(doc);
      renderStaleWarning(doc);
      renderKpis(doc);
      renderNetworkStats(doc);
      renderSchematicMap(doc);
      renderStationsSummary(doc);
      populateCarrierFilter();
      renderItems();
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

  els.mapResetBtn.addEventListener("click", () => {
    state.stationFilter = "";
    els.stationFilter.value = "";
    if (state.doc) {
      renderSchematicMap(state.doc);
      renderStationsSummary(state.doc);
      renderItems();
    }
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
      renderSchematicMap(state.doc);
      renderStationsSummary(state.doc);
      renderItems();
    }
  });

  els.carrierFilter.addEventListener("change", () => {
    state.carrierFilter = els.carrierFilter.value;
    if (state.doc) {
      renderItems();
    }
  });

  els.trainSearch.addEventListener("input", () => {
    state.searchQuery = els.trainSearch.value;
    if (state.doc) {
      renderItems();
    }
  });

  els.quickWetlinaBtn.addEventListener("click", () => openFeaturedTrain("wetlina"));
  els.quickBieszczadyBtn.addEventListener("click", () => openFeaturedTrain("bieszczady"));

  els.modalCloseBtn.addEventListener("click", closeDetailsModal);
  els.modal.addEventListener("click", (ev) => {
    if (ev.target === els.modal) {
      closeDetailsModal();
    }
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && !els.modal.hidden) {
      closeDetailsModal();
    }
  });

  void loadStats();
})();
