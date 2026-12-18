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
  const CATALOG_SOURCE_NOTE =
    "Szablon opracowany na podstawie plakatu zestawień dla stacji Tarnów (ważny 13.12.2026–13.03.2027), " +
    "przy założeniu niezmienności zestawienia na trasie.";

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
    power: { label: "Gniazdka elektryczne 230V", short: "230V" },
    usb: { label: "Wyłącznie gniazdka USB", short: "USB" },
    bike: { label: "Przewóz rowerów", short: "Rower" },
    wheelchair: { label: "Miejsca dla osób na wózkach (PRN)", short: "PRN" },
    bar: { label: "Wagon gastronomiczny / WARS", short: "BAR" },
    quiet: { label: "Strefa ciszy", short: "Cisza" },
    family: { label: "Miejsca dla rodzin / dzieci", short: "Rodzina" },
    combo: { label: "Wagon wielofunkcyjny COMBO", short: "COMBO" },
  };

  /* ---------- Consist catalog helpers (Tarnów 13.12.2026–13.03.2027) ---------- */

  function car(number, cls, label, amenities = []) {
    return { number: String(number), cls, label, amenities };
  }

  function makeDmuPairSet(extraNote) {
    return [
      car("1", "2", "2 kl. · PRN / rowery", ["ac", "wifi", "usb", "wheelchair", "bike"]),
      car("2", "2", "2 kl. · bezprzedz.", ["ac", "wifi", "usb"]),
      car("11", "2", "2 kl. · PRN / rowery", ["ac", "wifi", "usb", "wheelchair", "bike"]),
      car("12", "2", "2 kl. · bezprzedz.", ["ac", "wifi", "usb"]),
    ].map((c) => (extraNote ? { ...c } : c));
  }

  function makeStandardCombo6(withWifi) {
    const base = withWifi ? ["ac", "wifi", "power"] : ["ac", "power"];
    return [
      car("11", "1", "1 kl.", base),
      car("12", "2", "2 kl.", base),
      car("13", "2", "2 kl. · COMBO", [...base, "combo", "wheelchair", "bike", "family"]),
      car("14", "2", "2 kl.", base),
      car("15", "2", "2 kl.", base),
      car("16", "2", "2 kl. · rowery", [...base, "bike"]),
    ];
  }

  function makeStandardBar7(comboCar, withWifi, bikeCars = ["15", "16"]) {
    const base = withWifi ? ["ac", "wifi", "power"] : ["ac", "power"];
    return ["11", "12", "13", "14", "15", "16", "17"].map((num) => {
      if (num === "11") {
        return car(num, "1", "1 kl.", base);
      }
      if (num === "12") {
        return car(num, "BAR", "WARS · Bar", ["ac", "bar"]);
      }
      if (comboCar && num === comboCar) {
        return car(num, "2", "2 kl. · COMBO", [...base, "combo", "wheelchair", "bike", "family"]);
      }
      if (!comboCar && num === "13") {
        return car(num, "2", "2 kl. · PRN", [...base, "wheelchair"]);
      }
      if (bikeCars.includes(num)) {
        return car(num, "2", "2 kl. · rowery", [...base, "bike"]);
      }
      return car(num, "2", "2 kl.", base);
    });
  }

  const ZKA_KROSNO_ZAGORZ_FULL = {
    from: "Krosno",
    to: "Zagórz",
    period: "13 XII 2026 – 13 III 2027",
    title: "Odcinek ZKA: Krosno → Zagórz",
    description:
      "W terminie 13 XII 2026 – 13 III 2027 na odcinku Krosno – Sanok – Zagórz kursuje " +
      "Zastępcza Komunikacja Autobusowa (ZKA) skomunikowana ze składem kolejowym.",
  };

  const ZKA_KROSNO_ZAGORZ_SELECTED = {
    from: "Krosno",
    to: "Zagórz",
    period: "wybrane terminy (XII 2026 – I 2027)",
    title: "Odcinek ZKA: Krosno → Zagórz (wybrane terminy)",
    description:
      "W wybranych terminach (m.in. 18–23 XII 2026, 03–10 I 2027) na odcinku Krosno – Sanok – Zagórz " +
      "kursuje Zastępcza Komunikacja Autobusowa (ZKA).",
  };

  /**
   * Structured catalog of all 28 PKP Intercity trains departing Tarnów (13.12.2026–13.03.2027).
   * Trains NOT matching any entry return null and display an explicit "no defined consist" notice.
   */
  const CONSIST_CATALOG = [
    {
      id: "ic-wetlina",
      displayName: "IC Wetlina",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["30110", "30111", "33110", "33111"],
      nameKeywords: ["wetlina"],
      line: "P22",
      corridor: "Kraków Gł. – Tarnów – Biecz – Jasło – Krosno (+ ZKA → Zagórz)",
      traction: {
        type: "dmu",
        code: "SZT (2×2 człony)",
        label: "Spalinowy zespół trakcyjny (SZT · 4 człony: 1, 2, 11, 12)",
        unitSplit: [2, 2],
      },
      cars: makeDmuPairSet(),
      zka: ZKA_KROSNO_ZAGORZ_FULL,
      notes: "Wyłącznie gniazdka typu USB; klimatyzacja, Wi-Fi, przewóz rowerów. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-bieszczady-bis",
      displayName: "IC Bieszczady Bis",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["30174", "30175", "33174", "33175"],
      nameKeywords: ["bieszczady bis"],
      line: "P22",
      corridor: "Kraków Gł. – Tarnów – Biecz – Jasło – Krosno (+ ZKA → Zagórz)",
      traction: {
        type: "dmu",
        code: "SZT (2×2 człony)",
        label: "Spalinowy zespół trakcyjny (SZT · 4 człony: 1, 2, 11, 12)",
        unitSplit: [2, 2],
      },
      cars: makeDmuPairSet(),
      zka: ZKA_KROSNO_ZAGORZ_SELECTED,
      notes: "Wyłącznie gniazdka typu USB; klimatyzacja, Wi-Fi. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-bieszczady",
      displayName: "IC Bieszczady",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["30112", "30113", "33112", "33113"],
      nameKeywords: ["bieszczady"],
      line: "P22",
      corridor: "Kraków Gł. – Tarnów – Biecz – Jasło – Krosno (+ ZKA → Zagórz)",
      traction: {
        type: "dmu",
        code: "SZT (2×2 człony)",
        label: "Spalinowy zespół trakcyjny (SZT · 4 człony: 1, 2, 11, 12)",
        unitSplit: [2, 2],
      },
      cars: makeDmuPairSet(),
      zka: ZKA_KROSNO_ZAGORZ_FULL,
      notes: "Wyłącznie gniazdka typu USB; klimatyzacja, Wi-Fi, przewóz rowerów. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-malinowski",
      displayName: "IC Malinowski",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["30100", "30101", "33100", "33101", "3112", "3113", "1300"],
      nameKeywords: ["malinowski"],
      line: "P30",
      corridor: "Warszawa – Kraków Gł. – Tarnów – Nowy Sącz – Krynica-Zdrój",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 4 wagony (grupa krynicka: 9, 8, 7, 6)",
      },
      cars: [
        car("9", "1", "1 kl.", ["ac", "wifi", "power"]),
        car("8", "2", "2 kl. · PRN / rowery", ["ac", "wifi", "power", "wheelchair", "bike"]),
        car("7", "2", "2 kl.", ["ac", "wifi", "power"]),
        car("6", "2", "2 kl.", ["ac", "wifi", "power"]),
      ],
      zka: null,
      notes: "Grupa wagonów przez Tarnów (w kierunku Warszawy oznaczana jako nr 23, 22, 21, 20; przełączanie w Krakowie Gł.). " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "eip-pendolino",
      displayName: "EIP 3510/1 · 5312/3 (Pendolino)",
      category: "EIP",
      carriers: ["IC"],
      trainNumbers: ["3510", "3511", "5312", "5313"],
      nameKeywords: ["eip 3510", "eip 5312", "pendolino"],
      line: "Ex03",
      corridor: "Rzeszów Gł. – Tarnów – Kraków Gł. – Warszawa – Gdynia Gł.",
      traction: {
        type: "emu",
        code: "EZT ED250",
        label: "Elektryczny zespół trakcyjny (EZT ED250 · 7 członów: 1–7)",
      },
      cars: [
        car("1", "1", "1 kl.", ["ac", "wifi", "power"]),
        car("2", "2", "2 kl.", ["ac", "wifi", "power"]),
        car("3", "BAR/2", "BAR / 2 kl. · PRN", ["ac", "wifi", "power", "bar", "wheelchair"]),
        car("4", "2", "2 kl. · rowery", ["ac", "wifi", "power", "bike"]),
        car("5", "2", "2 kl.", ["ac", "wifi", "power"]),
        car("6", "2", "2 kl. · rodzina", ["ac", "wifi", "power", "family"]),
        car("7", "2", "2 kl. · strefa ciszy", ["ac", "wifi", "power", "quiet"]),
      ],
      zka: null,
      notes: "Rezerwacja obowiązkowa przed rozpoczęciem podróży. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-kasztelan",
      displayName: "IC Kasztelan",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["32116", "32117", "23116", "23117"],
      nameKeywords: ["kasztelan"],
      line: "P20",
      corridor: "Kraków Gł. – Tarnów – Tarnobrzeg – Zamość – Hrubieszów Miasto",
      traction: {
        type: "dmu",
        code: "SZT (2×2 człony)",
        label: "Spalinowy zespół trakcyjny (SZT · 4 człony: 1, 2, 11, 12)",
        unitSplit: [2, 2],
      },
      cars: makeDmuPairSet(),
      zka: null,
      notes: "Wyłącznie gniazdka typu USB; klimatyzacja, Wi-Fi. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-hetman",
      displayName: "IC Hetman",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["23112", "23113", "32112", "32113"],
      nameKeywords: ["hetman"],
      line: "P20",
      corridor: "Kraków Gł. – Tarnów – Tarnobrzeg – Zamość – Hrubieszów Miasto",
      traction: {
        type: "dmu",
        code: "SZT (2×2 człony)",
        label: "Spalinowy zespół trakcyjny (SZT · 4 człony: 1, 2, 11, 12)",
        unitSplit: [2, 2],
      },
      cars: makeDmuPairSet(),
      zka: null,
      notes: "Wyłącznie gniazdka typu USB; klimatyzacja, Wi-Fi. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "tlk-karpaty",
      displayName: "TLK Karpaty",
      category: "TLK",
      carriers: ["IC"],
      trainNumbers: ["30170", "30171", "33170", "33171", "35170", "35171"],
      nameKeywords: ["karpaty"],
      line: "P30",
      corridor: "Gdynia Gł. / Kraków Gł. – Tarnów – Nowy Sącz – Krynica-Zdrój",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 3 wagony (24, 23, 22 / 6, 7, 8)",
      },
      cars: [
        car("24", "1/2", "1/2 kl.", ["power"]),
        car("23", "2", "2 kl. · rowery", ["bike", "power"]),
        car("22", "2", "2 kl.", ["power"]),
      ],
      zka: null,
      notes: "W kierunku powrotnym wagony oznaczone nr 6, 7, 8 (przełączanie w Krakowie Gł.). " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "tlk-wit-stwosz",
      displayName: "TLK Wit Stwosz",
      category: "TLK",
      carriers: ["IC"],
      trainNumbers: ["33104", "33105", "30104", "30105", "31104", "31105"],
      nameKeywords: ["wit stwosz"],
      line: "P30",
      corridor: "Białystok – Warszawa – Kraków Gł. – Tarnów – Krynica-Zdrój",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 3 wagony (6, 7, 8 / 24, 23, 22)",
      },
      cars: [
        car("6", "1/2", "1/2 kl.", ["power"]),
        car("7", "2", "2 kl. · rowery", ["bike", "power"]),
        car("8", "2", "2 kl.", ["power"]),
      ],
      zka: null,
      notes: "Przełączanie wagonów na stacji Kraków Główny. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-przemyslanin",
      displayName: "IC Przemyślanin",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["30172", "30173", "33172", "33173"],
      nameKeywords: ["przemyslanin"],
      line: "P40",
      corridor: "Kraków Gł. – Tarnów – Rzeszów Gł. – Przemyśl Gł.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 6 wagonów (11–16)",
      },
      cars: makeStandardCombo6(true),
      zka: null,
      notes: "Wagon COMBO nr 13 (miejsca PRN, rowery, strefa rodzinna). " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-grottger",
      displayName: "IC Grottger",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["63104", "63105", "36104", "36105"],
      nameKeywords: ["grottger"],
      line: "Px51",
      corridor: "Wrocław Gł. – Katowice – Kraków Gł. – Tarnów – Przemyśl Gł.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 6 wagonów (11–16)",
      },
      cars: makeStandardCombo6(true),
      zka: null,
      notes: "Wagon COMBO nr 13. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-falat",
      displayName: "IC Fałat",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["37116", "37117", "73116", "73117"],
      nameKeywords: ["falat"],
      line: "P10",
      corridor: "Poznań Gł. – Wrocław Gł. – Kraków Gł. – Tarnów – Przemyśl Gł.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 6 wagonów (11–16)",
      },
      cars: makeStandardCombo6(false),
      zka: null,
      notes: "Wagon COMBO nr 13. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-mehoffer",
      displayName: "IC Mehoffer",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["73118", "73119", "83118", "83119", "37118", "37119", "38118", "38119"],
      nameKeywords: ["mehoffer"],
      line: "Px51",
      corridor: "Szczecin Gł. / Zielona Góra – Wrocław – Kraków – Tarnów – Przemyśl Gł.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 6 wagonów (11–16)",
      },
      cars: makeStandardCombo6(true),
      zka: null,
      notes: "Wagon COMBO nr 13. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-siemiradzki",
      displayName: "IC Siemiradzki",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["63108", "63109", "36108", "36109"],
      nameKeywords: ["siemiradzki"],
      line: "Px55",
      corridor: "Wrocław Gł. – Katowice – Kraków Gł. – Tarnów – Przemyśl Gł.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 7 wagonów (10–16)",
      },
      cars: [
        car("10", "1", "1 kl.", ["ac", "wifi", "power"]),
        car("11", "1", "1 kl.", ["ac", "wifi", "power"]),
        car("12", "2", "2 kl.", ["ac", "wifi", "power"]),
        car("13", "2", "2 kl. · COMBO", ["ac", "wifi", "power", "combo", "wheelchair", "bike", "family"]),
        car("14", "2", "2 kl.", ["ac", "wifi", "power"]),
        car("15", "2", "2 kl.", ["ac", "wifi", "power"]),
        car("16", "2", "2 kl. · rowery", ["ac", "wifi", "power", "bike"]),
      ],
      zka: null,
      notes: "Dwa wagony 1 kl. (10, 11) oraz wagon COMBO nr 13. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-smok-wawelski",
      displayName: "IC Smok Wawelski",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["23108", "23109", "32108", "32109"],
      nameKeywords: ["smok wawelski"],
      line: "",
      corridor: "Kraków Gł. – Tarnów – Rzeszów Gł. – Lublin Gł.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 3 wagony (11–13)",
      },
      cars: [
        car("11", "2", "2 kl.", ["ac", "wifi", "power"]),
        car("12", "2", "2 kl.", ["ac", "wifi", "power"]),
        car("13", "2", "2 kl.", ["ac", "wifi", "power"]),
      ],
      zka: null,
      notes: "Skład wyłącznie z wagonami 2 klasy. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-wawel",
      displayName: "IC Wawel (EC 56/57)",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["37002", "37003", "73002", "73003", "56", "57"],
      nameKeywords: ["wawel"],
      line: "Px51",
      corridor: "Przemyśl Gł. / Kraków Gł. – Tarnów – Wrocław – Berlin Hbf",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny międzynarodowy: lokomotywa + 6 wagonów (11–16)",
      },
      cars: [
        car("11", "1", "1 kl.", ["ac", "power"]),
        car("12", "BAR", "WARS · Bar", ["ac", "bar"]),
        car("13", "2", "2 kl. · PRN / rowery", ["ac", "power", "wheelchair", "bike"]),
        car("14", "2", "2 kl.", ["ac", "power"]),
        car("15", "2", "2 kl.", ["ac", "power"]),
        car("16", "2", "2 kl. · rowery", ["ac", "power", "bike"]),
      ],
      zka: null,
      notes: "Pociąg międzynarodowy do/z Berlin Hbf z wagonem gastronomicznym nr 12. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-galicja",
      displayName: "IC Galicja (EC 58/59)",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["37004", "37005", "73004", "73005", "58", "59"],
      nameKeywords: ["galicja"],
      line: "Px51",
      corridor: "Przemyśl Gł. – Tarnów – Kraków Gł. – Wrocław – Berlin Hbf",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny międzynarodowy: lokomotywa + 8 wagonów (11–18)",
      },
      cars: [
        car("11", "1", "1 kl.", ["ac", "power"]),
        car("12", "BAR", "WARS · Bar", ["ac", "bar"]),
        car("13", "2", "2 kl. · PRN", ["ac", "power", "wheelchair"]),
        car("14", "2", "2 kl.", ["ac", "power"]),
        car("15", "2", "2 kl.", ["ac", "power"]),
        car("16", "2", "2 kl. · rowery", ["ac", "power", "bike"]),
        car("17", "2", "2 kl.", ["ac", "power"]),
        car("18", "2", "2 kl.", ["ac", "power"]),
      ],
      zka: null,
      notes: "Pociąg międzynarodowy do/z Berlin Hbf z wagonem gastronomicznym nr 12. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-zefir",
      displayName: "IC Zefir",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["38106", "38107", "83106", "83107"],
      nameKeywords: ["zefir"],
      line: "P40",
      corridor: "Przemyśl Gł. – Tarnów – Kraków Gł. – Poznań – Ustka",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 8 wagonów (11–18)",
      },
      cars: [
        car("11", "1", "1 kl.", ["ac", "power"]),
        car("12", "BAR", "WARS · Bar", ["ac", "bar"]),
        car("13", "2", "2 kl.", ["ac", "power"]),
        car("14", "2", "2 kl. · COMBO", ["ac", "power", "combo", "wheelchair", "bike", "family"]),
        car("15", "2", "2 kl.", ["ac", "power"]),
        car("16", "2", "2 kl.", ["ac", "power"]),
        car("17", "2", "2 kl.", ["ac", "power"]),
        car("18", "2", "2 kl.", ["ac", "power"]),
      ],
      zka: null,
      notes: "Wagon gastronomiczny nr 12 i wagon COMBO nr 14. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-wyczolkowski",
      displayName: "IC Wyczółkowski",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["38108", "38109", "83108", "83109"],
      nameKeywords: ["wyczolkowski"],
      line: "Px55",
      corridor: "Przemyśl Gł. – Tarnów – Kraków Gł. – Wrocław – Szczecin / Świnoujście",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 7 wagonów (11–17)",
      },
      cars: makeStandardBar7("14", true, ["15"]),
      zka: null,
      notes: "Wagon gastronomiczny nr 12 i wagon COMBO nr 14. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-kossak",
      displayName: "IC Kossak",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["38110", "38111", "83110", "83111"],
      nameKeywords: ["kossak"],
      line: "P10",
      corridor: "Przemyśl Gł. – Tarnów – Kraków Gł. – Poznań – Kołobrzeg",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 7 wagonów (11–17)",
      },
      cars: makeStandardBar7(null, false, ["15", "16"]),
      zka: null,
      notes: "Wagon gastronomiczny nr 12 oraz wagony rowerowe nr 15 i 16. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-szkuner",
      displayName: "IC Szkuner",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["38112", "38113", "83112", "83113"],
      nameKeywords: ["szkuner"],
      line: "P40",
      corridor: "Przemyśl Gł. – Tarnów – Kraków Gł. – Poznań – Ustka",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 7 wagonów (11–17)",
      },
      cars: makeStandardBar7(null, false, ["15", "16"]),
      zka: null,
      notes: "Wagon gastronomiczny nr 12 oraz wagony rowerowe nr 15 i 16. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-matejko",
      displayName: "IC Matejko",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["38114", "38115", "83114", "83115"],
      nameKeywords: ["matejko"],
      line: "Px55",
      corridor: "Przemyśl Gł. – Tarnów – Kraków Gł. – Wrocław – Szczecin Gł.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 7 wagonów (11–17)",
      },
      cars: makeStandardBar7(null, false, ["15", "16"]),
      zka: null,
      notes: "Wagon gastronomiczny nr 12 oraz wagony rowerowe nr 15 i 16. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-slazak",
      displayName: "IC Ślązak",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["83130", "83131", "38130", "38131"],
      nameKeywords: ["slazak"],
      line: "P40",
      corridor: "Szczecin Gł. – Poznań – Wrocław – Kraków – Tarnów – Przemyśl Gł.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 7 wagonów (11–17)",
      },
      cars: makeStandardBar7("15", false, []),
      zka: null,
      notes: "Wagon gastronomiczny nr 12 i wagon COMBO nr 15. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-wyspianski",
      displayName: "IC Wyspiański",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["63100", "63101", "36100", "36101"],
      nameKeywords: ["wyspianski"],
      line: "P10",
      corridor: "Wrocław Gł. – Kraków Gł. – Tarnów – Rzeszów – Przemyśl Gł.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny: lokomotywa + 7 wagonów (11–17)",
      },
      cars: makeStandardBar7("15", false, []),
      zka: null,
      notes: "Wagon gastronomiczny nr 12 i wagon COMBO nr 15. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-via-regia",
      displayName: "IC Via Regia (134/135)",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["36008", "36009", "63008", "63009", "134", "135"],
      nameKeywords: ["via regia"],
      line: "Px52",
      corridor: "Przemyśl Gł. – Tarnów – Kraków Gł. – Wrocław – Leipzig Hbf",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny międzynarodowy: lokomotywa + 5 wagonów (11, 13–16)",
      },
      cars: [
        car("11", "1", "1 kl.", ["ac", "power"]),
        car("13", "2", "2 kl.", ["ac", "power"]),
        car("14", "2", "2 kl.", ["ac", "power"]),
        car("15", "2", "2 kl.", ["ac", "power"]),
        car("16", "2", "2 kl.", ["ac", "power"]),
      ],
      zka: null,
      notes: "Pociąg międzynarodowy do/z Leipzig Hbf (brak wagonu nr 12). " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-cracovia",
      displayName: "IC Cracovia (EC 114/115)",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["34008", "34009", "43008", "43009", "114", "115"],
      nameKeywords: ["cracovia"],
      line: "Px61",
      corridor: "Przemyśl Gł. – Tarnów – Kraków Gł. – Ostrava – Praha hl.n.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny międzynarodowy: lokomotywa + 6 wagonów (352–347)",
      },
      cars: [
        car("352", "1", "1 kl.", ["ac", "power"]),
        car("351", "BAR", "WARS · Bar", ["ac", "bar"]),
        car("350", "2", "2 kl. · PRN / rowery", ["ac", "power", "wheelchair", "bike"]),
        car("349", "2", "2 kl.", ["ac", "power"]),
        car("348", "2", "2 kl.", ["ac", "power"]),
        car("347", "2", "2 kl.", ["ac", "power"]),
      ],
      zka: null,
      notes: "Pociąg międzynarodowy do/z Praha hl.n. z wagonem gastronomicznym nr 351. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-ursa",
      displayName: "IC Ursa (430/431)",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["430", "431", "37010", "37011", "73010", "73011"],
      nameKeywords: ["ursa"],
      line: "",
      corridor: "Berlin-Charlottenburg / Świnoujście – Poznań – Kraków – Tarnów – Przemyśl Gł.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny nocny: lokomotywa + 8 wagonów (31, 30, 10–12, 16–18)",
      },
      cars: [
        car("31", "WL", "Sypialny (WL)", ["ac"]),
        car("30", "BC", "Kuszetka (Bc)", ["ac"]),
        car("10", "2", "2 kl. · COMBO", ["ac", "power", "combo", "wheelchair", "bike", "family"]),
        car("11", "2", "2 kl.", ["ac", "power"]),
        car("12", "2", "2 kl.", ["ac", "power"]),
        car("16", "2", "2 kl. · rowery", ["ac", "power", "bike"]),
        car("17", "2", "2 kl.", ["ac", "power"]),
        car("18", "2", "2 kl.", ["ac", "power"]),
      ],
      zka: null,
      notes: "Skład nocny (grupy Berlin i Świnoujście): sypialny nr 31, kuszetka nr 30, COMBO nr 10. " + CATALOG_SOURCE_NOTE,
    },
    {
      id: "ic-carpatia",
      displayName: "IC Carpatia (416/417)",
      category: "IC",
      carriers: ["IC"],
      trainNumbers: ["416", "417", "43014", "43015", "34014", "34015"],
      nameKeywords: ["carpatia"],
      line: "",
      corridor: "Budapest / München / Praha – Bohumin – Kraków – Tarnów – Przemyśl Gł.",
      traction: {
        type: "locomotive",
        code: "Lokomotywa",
        label: "Skład klasyczny nocny: lokomotywa + 7 wagonów (352, 351, 348–343)",
      },
      cars: [
        car("352", "2", "2 kl. · Budapest", ["ac", "power"]),
        car("351", "WL", "Sypialny · Budapest", ["ac"]),
        car("348", "2", "2 kl. · München", ["ac", "power"]),
        car("347", "2", "2 kl. · München", ["ac", "power"]),
        car("346", "BC", "Kuszetka · München", ["ac"]),
        car("344", "2", "2 kl. · Praha", ["ac", "power"]),
        car("343", "WL", "Sypialny · Praha", ["ac"]),
      ],
      zka: null,
      notes: "Międzynarodowy skład nocny z grupami wagonów do Budapesztu, Monachium i Pragi. " + CATALOG_SOURCE_NOTE,
    },
  ];

  const CONSIST_BY_ID = new Map(CONSIST_CATALOG.map((entry) => [entry.id, entry]));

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
      pillOffsetY: 16,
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
      pillOffsetY: 16,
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
    sortBy: "status",
    sortDir: "desc",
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
    featuredLabel: $("featured-corridor-label"),
    quickWetlinaBtn: $("quick-wetlina-btn"),
    quickBieszczadyBtn: $("quick-bieszczady-btn"),
    catalogPreviewSelect: $("catalog-preview-select"),
    sortButtons: Array.from(document.querySelectorAll(".sort-btn[data-sort]")),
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
    modalConsistSummary: $("modal-consist-summary"),
    modalConsistEmpty: $("modal-consist-empty"),
    modalConsistEmptyText: $("modal-consist-empty-text"),
    modalZkaNotice: $("modal-zka-notice"),
    modalZkaTitle: $("modal-zka-title"),
    modalZkaDesc: $("modal-zka-desc"),
    consistStage: $("consist-stage"),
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

  /* ---------- Strict catalog resolver (returns null if no defined consist) ---------- */

  function extractTrainNumberTokens(rawNumber) {
    const clean = safeText(rawNumber, "");
    const tokens = new Set();
    const slashRe = /(\d{2,6})\/(\d)/g;
    let m;
    while ((m = slashRe.exec(clean)) !== null) {
      const base = m[1];
      const altDigit = m[2];
      tokens.add(base);
      tokens.add(base.slice(0, -1) + altDigit);
    }
    const numRe = /\b(\d{2,6})\b/g;
    while ((m = numRe.exec(clean)) !== null) {
      tokens.add(m[1]);
    }
    return tokens;
  }

  function isIntercityCarrier(item) {
    const carrierUpper = safeText(item.carrierCode, "").toUpperCase();
    if (carrierUpper === "IC") {
      return true;
    }
    if (carrierUpper && carrierUpper !== "IC") {
      return false;
    }
    return /^\s*(IC|TLK|EIP|EIC|EC|EN)\b/i.test(safeText(item.trainNumber, ""));
  }

  function resolveConsist(item) {
    if (!item || item.kind === "route") {
      return null;
    }
    if (!isIntercityCarrier(item)) {
      return null;
    }

    const numTokens = extractTrainNumberTokens(item.trainNumber);
    for (const entry of CONSIST_CATALOG) {
      for (const knownNum of entry.trainNumbers) {
        if (numTokens.has(knownNum)) {
          return entry;
        }
      }
    }

    const fullNorm = normalizeSearch(`${item.trainNumber} ${item.trainName}`);
    for (const entry of CONSIST_CATALOG) {
      for (const kw of entry.nameKeywords) {
        if (kw && fullNorm.includes(kw)) {
          return entry;
        }
      }
    }

    return null;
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
      ["Katalog zestawień", `${CONSIST_CATALOG.length} pociągów PKP Intercity (szablon Tarnów 13.12.2026–13.03.2027)`],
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

  /* ---------- Stations strip, filters, catalog select & departure board ---------- */

  function populateCatalogPreviewSelect() {
    if (!els.catalogPreviewSelect) {
      return;
    }
    const frag = document.createDocumentFragment();
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = `Katalog składów Tarnów (${CONSIST_CATALOG.length} pociągów)…`;
    frag.appendChild(placeholder);

    for (const entry of CONSIST_CATALOG) {
      const opt = document.createElement("option");
      opt.value = entry.id;
      const unitDesc = entry.traction.type === "locomotive"
        ? `Lok + ${entry.cars.length} wag.`
        : `${entry.traction.type.toUpperCase()} · ${entry.cars.length} czł.`;
      const zkaSuffix = entry.zka ? " + ZKA" : "";
      opt.textContent = `${entry.displayName} [${unitDesc}${zkaSuffix}]`;
      frag.appendChild(opt);
    }
    els.catalogPreviewSelect.replaceChildren(frag);
  }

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
    if (state.doc && Array.isArray(state.doc.routes)) {
      for (const route of state.doc.routes) {
        for (const c of normalizeCarriersList(route.carriers, route.carrier_code)) {
          carriersSet.add(c);
        }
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

  const SORT_DEFAULT_DIR = {
    carrier: "asc",
    train: "asc",
    station: "asc",
    status: "desc",
  };

  function isCatalogTrainOnRoute(catalogId) {
    const entry = CONSIST_BY_ID.get(catalogId);
    if (!entry) {
      return false;
    }
    return state.items.some(
      (item) =>
        item.kind === "train" &&
        item.rawStatus === "Running" &&
        resolveConsist(item) === entry
    );
  }

  function updateFeaturedShortcuts() {
    const showWetlina = isCatalogTrainOnRoute("ic-wetlina");
    const showBieszczady = isCatalogTrainOnRoute("ic-bieszczady");
    if (els.quickWetlinaBtn) {
      els.quickWetlinaBtn.hidden = !showWetlina;
    }
    if (els.quickBieszczadyBtn) {
      els.quickBieszczadyBtn.hidden = !showBieszczady;
    }
    if (els.featuredLabel) {
      els.featuredLabel.hidden = !showWetlina && !showBieszczady;
    }
  }

  function compareItems(a, b) {
    const dir = state.sortDir === "asc" ? 1 : -1;
    let cmp = 0;
    if (state.sortBy === "carrier") {
      cmp = (a.carrierCode || "").localeCompare(b.carrierCode || "", "pl");
    } else if (state.sortBy === "train") {
      cmp = a.trainNumber.localeCompare(b.trainNumber, "pl", { numeric: true });
      if (cmp === 0) {
        cmp = a.trainName.localeCompare(b.trainName, "pl");
      }
    } else if (state.sortBy === "station") {
      cmp = a.stationName.localeCompare(b.stationName, "pl");
    } else {
      cmp = a.status.severity - b.status.severity;
      if (cmp === 0) {
        cmp = (a.delayMinutes ?? -1) - (b.delayMinutes ?? -1);
      }
    }
    if (cmp !== 0) {
      return cmp * dir;
    }
    const numTie = a.trainNumber.localeCompare(b.trainNumber, "pl", { numeric: true });
    if (numTie !== 0) {
      return numTie;
    }
    return a.stationName.localeCompare(b.stationName, "pl");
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

  function renderItems() {
    updateSortHeaders();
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
    filtered.sort(compareItems);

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
      const matchedConsist = resolveConsist(item);

      const colCarrier = document.createElement("div");
      colCarrier.className = "board-row__carrier";
      colCarrier.appendChild(createCarrierBadgesGroup(item.carriers));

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
      if ((matchedConsist && matchedConsist.zka) || isZkaCorridorItem(item)) {
        const zkaTag = document.createElement("span");
        zkaTag.className = "mini-tag mini-tag--zka";
        zkaTag.textContent = "ZKA: Krosno → Zagórz";
        tagsWrap.appendChild(zkaTag);
      }
      if (matchedConsist) {
        const consistTag = document.createElement("span");
        consistTag.className = "mini-tag";
        consistTag.textContent = matchedConsist.traction.type === "locomotive"
          ? `Skład: Lok + ${matchedConsist.cars.length} wag.`
          : `Skład: ${matchedConsist.traction.code} (${matchedConsist.cars.length} czł.)`;
        tagsWrap.appendChild(consistTag);
      }
      const snapTag = document.createElement("span");
      snapTag.className = "mini-tag";
      snapTag.textContent = item.kind === "train"
        ? `Zapisów: ${item.snapshotsCount}`
        : `Kursy: ${item.uniqueCourses} · Odwoł.: ${item.cancelledCourses}`;
      tagsWrap.appendChild(snapTag);
      colTrain.appendChild(tagsWrap);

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

  /* ---------- SVG Amenity Icons & Exact Train Consist Renderer ---------- */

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

    if (code === "ac") {
      g.appendChild(svgEl("line", { x1: 7, y1: 2.5, x2: 7, y2: 11.5, stroke: "#38bdf8", "stroke-width": 1.3 }));
      g.appendChild(svgEl("line", { x1: 2.5, y1: 7, x2: 11.5, y2: 7, stroke: "#38bdf8", "stroke-width": 1.3 }));
      g.appendChild(svgEl("line", { x1: 4, y1: 4, x2: 10, y2: 10, stroke: "#38bdf8", "stroke-width": 1.1 }));
      g.appendChild(svgEl("line", { x1: 10, y1: 4, x2: 4, y2: 10, stroke: "#38bdf8", "stroke-width": 1.1 }));
    } else if (code === "wifi") {
      g.appendChild(svgEl("path", { d: "M 3 6.2 A 5.6 5.6 0 0 1 11 6.2", fill: "none", stroke: "#4ade80", "stroke-width": 1.3 }));
      g.appendChild(svgEl("path", { d: "M 4.7 8.4 A 3.2 3.2 0 0 1 9.3 8.4", fill: "none", stroke: "#4ade80", "stroke-width": 1.3 }));
      g.appendChild(svgEl("circle", { cx: 7, cy: 10.6, r: 1.1, fill: "#4ade80" }));
    } else if (code === "power") {
      g.appendChild(svgEl("polygon", { points: "8,2 4,7.6 7.1,7.6 6,12 10.2,6.4 7.2,6.4", fill: "#ffb300" }));
    } else if (code === "usb") {
      g.appendChild(svgEl("rect", { x: 4.2, y: 2.5, width: 5.6, height: 3.6, fill: "none", stroke: "#38bdf8", "stroke-width": 1.1 }));
      g.appendChild(svgEl("rect", { x: 3.2, y: 6.1, width: 7.6, height: 3.4, fill: "#38bdf8" }));
      g.appendChild(svgEl("line", { x1: 7, y1: 9.5, x2: 7, y2: 12, stroke: "#38bdf8", "stroke-width": 1.4 }));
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
    } else if (code === "family") {
      g.appendChild(svgEl("circle", { cx: 4.8, cy: 4.4, r: 1.3, fill: "#fde047" }));
      g.appendChild(svgEl("line", { x1: 4.8, y1: 6.1, x2: 4.8, y2: 11, stroke: "#fde047", "stroke-width": 1.3 }));
      g.appendChild(svgEl("circle", { cx: 9.4, cy: 6.2, r: 1.1, fill: "#fde047" }));
      g.appendChild(svgEl("line", { x1: 9.4, y1: 7.7, x2: 9.4, y2: 11, stroke: "#fde047", "stroke-width": 1.2 }));
    } else if (code === "combo") {
      g.appendChild(svgEl("rect", { x: 2.5, y: 2.5, width: 4, height: 4, fill: "#4ade80" }));
      g.appendChild(svgEl("rect", { x: 7.5, y: 2.5, width: 4, height: 4, fill: "#fb923c" }));
      g.appendChild(svgEl("rect", { x: 2.5, y: 7.5, width: 4, height: 4, fill: "#38bdf8" }));
      g.appendChild(svgEl("rect", { x: 7.5, y: 7.5, width: 4, height: 4, fill: "#fde047" }));
    } else {
      g.appendChild(svgEl("circle", { cx: 7, cy: 7, r: 2.5, fill: "#e2e8f0" }));
    }

    return g;
  }

  function classVisual(cls) {
    if (cls === "1") {
      return { primary: "#ffb300", secondary: null, badgeText: "1 KL", textFill: "#05080d" };
    }
    if (cls === "1/2") {
      return { primary: "#ffb300", secondary: "#22c55e", badgeText: "1/2", textFill: "#05080d" };
    }
    if (cls === "BAR") {
      return { primary: "#ef4444", secondary: null, badgeText: "BAR", textFill: "#ffffff" };
    }
    if (cls === "BAR/2") {
      return { primary: "#ef4444", secondary: "#22c55e", badgeText: "BAR/2", textFill: "#ffffff" };
    }
    if (cls === "WL") {
      return { primary: "#3b82f6", secondary: null, badgeText: "SYP.", textFill: "#ffffff" };
    }
    if (cls === "BC") {
      return { primary: "#06b6d4", secondary: null, badgeText: "KUSZ.", textFill: "#05080d" };
    }
    if (cls === "LOK") {
      return { primary: "#38bdf8", secondary: null, badgeText: "LOK", textFill: "#05080d" };
    }
    return { primary: "#22c55e", secondary: null, badgeText: "2 KL", textFill: "#05080d" };
  }

  function buildRenderUnits(consist) {
    const tType = consist.traction.type;
    const cars = consist.cars || [];
    const units = [];

    if (tType === "locomotive") {
      units.push({
        shape: "loco",
        roof: "electric",
        code: consist.traction.code || "LOK",
        subLabel: "Lokomotywa",
        cls: "LOK",
        amenities: [],
        coupledHardToNext: false,
      });
      for (const c of cars) {
        units.push({
          shape: "coach",
          roof: "ac",
          code: `Wagon ${c.number}`,
          subLabel: c.label,
          cls: c.cls,
          amenities: c.amenities || [],
          coupledHardToNext: true,
        });
      }
      return units;
    }

    if (tType === "dmu") {
      const split = Array.isArray(consist.traction.unitSplit) && consist.traction.unitSplit.length > 0
        ? consist.traction.unitSplit
        : [cars.length];
      let offset = 0;
      for (const groupSize of split) {
        for (let i = 0; i < groupSize && offset < cars.length; i += 1, offset += 1) {
          const c = cars[offset];
          const isFirstInSet = i === 0;
          const isLastInSet = i === groupSize - 1 || offset === cars.length - 1;
          units.push({
            shape: isFirstInSet ? "head" : isLastInSet ? "tail" : "mid",
            roof: "diesel",
            code: `Człon ${c.number}`,
            subLabel: c.label,
            cls: c.cls,
            amenities: c.amenities || [],
            coupledHardToNext: !isLastInSet,
          });
        }
      }
      return units;
    }

    // EMU (e.g. 7-car Pendolino)
    cars.forEach((c, idx) => {
      const isFirst = idx === 0;
      const isLast = idx === cars.length - 1;
      const hasPanto = idx === 1 || idx === cars.length - 2;
      units.push({
        shape: isFirst ? "head" : isLast ? "tail" : "mid",
        roof: hasPanto ? "electric" : "ac",
        code: `Człon ${c.number}`,
        subLabel: c.label,
        cls: c.cls,
        amenities: c.amenities || [],
        coupledHardToNext: !isLast,
      });
    });
    return units;
  }

  function renderConsistSvg(consist, carrierCode) {
    const units = buildRenderUnits(consist);
    const CAR_W = 148;
    const LOCO_W = 136;
    const GAP_SOFT = 10;
    const GAP_COUPLER = 18;
    const PAD_L = 24;
    const ZKA_SECTION_W = consist.zka ? 250 : 0;

    let railEndX = PAD_L;
    for (let i = 0; i < units.length; i += 1) {
      const u = units[i];
      const w = u.shape === "loco" ? LOCO_W : CAR_W;
      railEndX += w;
      if (i < units.length - 1) {
        railEndX += u.coupledHardToNext ? GAP_SOFT : GAP_COUPLER;
      }
    }
    railEndX += 24;

    const totalW = Math.max(580, railEndX + ZKA_SECTION_W + 24);
    const H = 222;
    const RAIL_Y = 162;
    const BODY_TOP = 76;
    const BODY_H = 72;

    const svg = svgEl("svg", {
      width: totalW,
      height: H,
      viewBox: `0 0 ${totalW} ${H}`,
      role: "img",
      "aria-label": `Schemat składu: ${consist.displayName}`,
    });

    // Zone 1 header bracket: CZĘŚĆ KOLEJOWA
    const railZoneLabel = consist.traction.type === "locomotive"
      ? `CZĘŚĆ KOLEJOWA · LOKOMOTYWA + ${consist.cars.length} WAGONÓW (← KIERUNEK JAZDY)`
      : `CZĘŚĆ KOLEJOWA · ${consist.traction.code.toUpperCase()} · ${consist.cars.length} CZŁONÓW (← KIERUNEK JAZDY)`;
    svg.appendChild(svgEl("rect", {
      x: PAD_L,
      y: 12,
      width: Math.max(220, railEndX - PAD_L - 12),
      height: 20,
      fill: "#0f1c2e",
      stroke: "#38bdf8",
      "stroke-width": 1.2,
    }));
    const railZoneText = svgEl("text", {
      x: PAD_L + 8,
      y: 25,
      fill: "#bae6fd",
      "font-family": "var(--font-mono)",
      "font-size": 9.5,
      "font-weight": 800,
    });
    railZoneText.textContent = railZoneLabel;
    svg.appendChild(railZoneText);

    // Track ballast, sleepers & twin steel rails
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
    svg.appendChild(svgEl("line", { x1: 8, y1: RAIL_Y, x2: railEndX, y2: RAIL_Y, stroke: "#94a3b8", "stroke-width": 2.5 }));
    svg.appendChild(svgEl("line", { x1: 8, y1: RAIL_Y + 6, x2: railEndX, y2: RAIL_Y + 6, stroke: "#475569", "stroke-width": 1.5 }));

    // Render every vehicle in exact order
    let x = PAD_L;
    units.forEach((u, idx) => {
      const w = u.shape === "loco" ? LOCO_W : CAR_W;
      const gap = u.coupledHardToNext ? GAP_SOFT : GAP_COUPLER;
      const cv = classVisual(u.cls);
      const isLoco = u.shape === "loco";
      const isHead = u.shape === "head";
      const isTail = u.shape === "tail";

      const vg = svgEl("g");
      const vTitle = svgEl("title");
      vTitle.textContent = `${u.code} (${u.subLabel})`;
      vg.appendChild(vTitle);

      // Coupler / gangway to next unit
      if (idx < units.length - 1) {
        vg.appendChild(svgEl("rect", {
          x: x + w,
          y: BODY_TOP + 49,
          width: gap,
          height: 5,
          fill: u.coupledHardToNext ? "#475569" : "#ffb300",
        }));
        if (u.coupledHardToNext) {
          vg.appendChild(svgEl("rect", {
            x: x + w + 2,
            y: BODY_TOP + 12,
            width: gap - 4,
            height: 44,
            fill: "#1e293b",
            stroke: "#334155",
            "stroke-width": 1,
          }));
        }
      }

      // Roof equipment
      if (u.roof === "electric") {
        const px = x + w / 2;
        vg.appendChild(svgEl("path", {
          d: `M ${px - 18} ${BODY_TOP} L ${px - 6} ${BODY_TOP - 16} L ${px + 12} ${BODY_TOP - 16} L ${px + 2} ${BODY_TOP}`,
          fill: "none",
          stroke: "#ffb300",
          "stroke-width": 2,
        }));
        vg.appendChild(svgEl("line", {
          x1: px - 14,
          y1: BODY_TOP - 18,
          x2: px + 20,
          y2: BODY_TOP - 18,
          stroke: "#ffd166",
          "stroke-width": 2.4,
        }));
      } else if (u.roof === "diesel") {
        vg.appendChild(svgEl("rect", {
          x: x + 32,
          y: BODY_TOP - 7,
          width: 36,
          height: 7,
          fill: "#334155",
          stroke: "#64748b",
          "stroke-width": 1,
        }));
        vg.appendChild(svgEl("rect", {
          x: x + 78,
          y: BODY_TOP - 5,
          width: 14,
          height: 5,
          fill: "#475569",
        }));
      } else {
        vg.appendChild(svgEl("rect", {
          x: x + w / 2 - 22,
          y: BODY_TOP - 5,
          width: 44,
          height: 5,
          fill: "#263449",
          stroke: "#475569",
          "stroke-width": 1,
        }));
      }

      // Main chassis body
      if (isHead) {
        vg.appendChild(svgEl("polygon", {
          points: `${x + 18},${BODY_TOP} ${x + w},${BODY_TOP} ${x + w},${BODY_TOP + BODY_H} ${x},${BODY_TOP + BODY_H} ${x},${BODY_TOP + 28}`,
          fill: "#162234",
          stroke: "#5e7a9e",
          "stroke-width": 2,
        }));
      } else if (isTail) {
        vg.appendChild(svgEl("polygon", {
          points: `${x},${BODY_TOP} ${x + w - 18},${BODY_TOP} ${x + w},${BODY_TOP + 28} ${x + w},${BODY_TOP + BODY_H} ${x},${BODY_TOP + BODY_H}`,
          fill: "#162234",
          stroke: "#5e7a9e",
          "stroke-width": 2,
        }));
      } else if (isLoco) {
        vg.appendChild(svgEl("polygon", {
          points: `${x + 12},${BODY_TOP} ${x + w - 12},${BODY_TOP} ${x + w},${BODY_TOP + 20} ${x + w},${BODY_TOP + BODY_H} ${x},${BODY_TOP + BODY_H} ${x},${BODY_TOP + 20}`,
          fill: "#1a283d",
          stroke: "#7dd3fc",
          "stroke-width": 2,
        }));
      } else {
        vg.appendChild(svgEl("rect", {
          x,
          y: BODY_TOP,
          width: w,
          height: BODY_H,
          fill: "#131d2d",
          stroke: "#4b6484",
          "stroke-width": 2,
        }));
      }

      // Class top stripe (supports split 1/2 and BAR/2)
      const stripeX = isHead ? x + 16 : isLoco ? x + 11 : x + 1;
      const stripeW = isHead || isTail ? w - 17 : isLoco ? w - 22 : w - 2;
      vg.appendChild(svgEl("rect", { x: stripeX, y: BODY_TOP + 1, width: stripeW, height: 6, fill: cv.primary }));
      if (cv.secondary) {
        vg.appendChild(svgEl("rect", {
          x: stripeX + stripeW / 2,
          y: BODY_TOP + 1,
          width: stripeW / 2,
          height: 6,
          fill: cv.secondary,
        }));
      }

      // Interior details & icons
      if (isLoco) {
        vg.appendChild(svgEl("rect", { x: x + 10, y: BODY_TOP + 15, width: 22, height: 16, fill: "#0b1220", stroke: "#38bdf8", "stroke-width": 1.2 }));
        vg.appendChild(svgEl("rect", { x: x + w - 32, y: BODY_TOP + 15, width: 22, height: 16, fill: "#0b1220", stroke: "#38bdf8", "stroke-width": 1.2 }));
        for (let lx = x + 42; lx <= x + w - 46; lx += 8) {
          vg.appendChild(svgEl("line", { x1: lx, y1: BODY_TOP + 16, x2: lx, y2: BODY_TOP + 34, stroke: "#475569", "stroke-width": 2 }));
        }
        vg.appendChild(svgEl("rect", { x: x + 2, y: BODY_TOP + 50, width: 5, height: 7, fill: "#ffd166" }));
        const locoText = svgEl("text", {
          x: x + w / 2,
          y: BODY_TOP + 54,
          "text-anchor": "middle",
          fill: "#e2e8f0",
          "font-family": "var(--font-mono)",
          "font-size": 11,
          "font-weight": 800,
        });
        locoText.textContent = `${carrierCode ? `${carrierCode} · ` : ""}${u.code}`;
        vg.appendChild(locoText);
      } else {
        const winStart = isHead ? x + 26 : x + 10;
        const winEnd = isTail ? x + w - 26 : x + w - 10;
        const winCount = 5;
        const slot = (winEnd - winStart) / winCount;
        for (let wi = 0; wi < winCount; wi += 1) {
          vg.appendChild(svgEl("rect", {
            x: winStart + wi * slot + 2,
            y: BODY_TOP + 14,
            width: Math.max(10, slot - 5),
            height: 18,
            fill: "#09101b",
            stroke: "#384f6e",
            "stroke-width": 1,
          }));
        }
        if (isHead) {
          vg.appendChild(svgEl("polygon", {
            points: `${x + 17},${BODY_TOP + 11} ${x + 23},${BODY_TOP + 11} ${x + 23},${BODY_TOP + 32} ${x + 4},${BODY_TOP + 32}`,
            fill: "#0b1220",
            stroke: "#38bdf8",
            "stroke-width": 1.2,
          }));
          vg.appendChild(svgEl("rect", { x: x + 2, y: BODY_TOP + 52, width: 5, height: 6, fill: "#ffd166" }));
        } else if (isTail) {
          vg.appendChild(svgEl("polygon", {
            points: `${x + w - 23},${BODY_TOP + 11} ${x + w - 17},${BODY_TOP + 11} ${x + w - 4},${BODY_TOP + 32} ${x + w - 23},${BODY_TOP + 32}`,
            fill: "#0b1220",
            stroke: "#38bdf8",
            "stroke-width": 1.2,
          }));
          vg.appendChild(svgEl("rect", { x: x + w - 7, y: BODY_TOP + 52, width: 5, height: 6, fill: "#ff4d5e" }));
        }

        // Class badge on body
        vg.appendChild(svgEl("rect", { x: x + 8, y: BODY_TOP + 39, width: 38, height: 16, fill: cv.primary }));
        const clsText = svgEl("text", {
          x: x + 27,
          y: BODY_TOP + 51,
          "text-anchor": "middle",
          fill: cv.textFill,
          "font-family": "var(--font-mono)",
          "font-size": 9.5,
          "font-weight": 800,
        });
        clsText.textContent = cv.badgeText;
        vg.appendChild(clsText);

        // Amenity icons on lower body (up to 5 per car)
        u.amenities.slice(0, 5).forEach((amCode, aIdx) => {
          vg.appendChild(drawAmenityIcon(amCode, x + 51 + aIdx * 17, BODY_TOP + 40, 14));
        });
      }

      // Bogies & wheels
      const wheelXs = [x + 26, x + 46, x + w - 46, x + w - 26];
      vg.appendChild(svgEl("rect", { x: x + 18, y: BODY_TOP + BODY_H, width: 36, height: 6, fill: "#263449" }));
      vg.appendChild(svgEl("rect", { x: x + w - 54, y: BODY_TOP + BODY_H, width: 36, height: 6, fill: "#263449" }));
      for (const wx of wheelXs) {
        vg.appendChild(svgEl("circle", { cx: wx, cy: RAIL_Y - 5, r: 6, fill: "#0f172a", stroke: "#94a3b8", "stroke-width": 2 }));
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
      codeLabel.textContent = u.code;
      vg.appendChild(codeLabel);

      const subLabel = svgEl("text", {
        x: x + w / 2,
        y: RAIL_Y + 46,
        "text-anchor": "middle",
        fill: "#93a4bc",
        "font-family": "var(--font-mono)",
        "font-size": 9,
      });
      subLabel.textContent = u.subLabel.slice(0, 22);
      vg.appendChild(subLabel);

      svg.appendChild(vg);
      x += w + gap;
    });

    // Zone 2 (optional): ZKA Krosno -> Zagórz bus replacement section
    if (consist.zka) {
      const stopX = railEndX;
      const busX = stopX + 82;
      const busW = 154;

      // Zone 2 header bracket
      svg.appendChild(svgEl("rect", {
        x: stopX + 10,
        y: 12,
        width: busX + busW - stopX - 6,
        height: 20,
        fill: "#2c180b",
        stroke: "#fb923c",
        "stroke-width": 1.4,
      }));
      const zkaZoneText = svgEl("text", {
        x: stopX + 18,
        y: 25,
        fill: "#fed7aa",
        "font-family": "var(--font-mono)",
        "font-size": 9.5,
        "font-weight": 800,
      });
      zkaZoneText.textContent = `ODCINEK ZKA · ${consist.zka.from.toUpperCase()} → ${consist.zka.to.toUpperCase()}`;
      svg.appendChild(zkaZoneText);

      // Vertical station divider + rail buffer stop
      svg.appendChild(svgEl("line", {
        x1: stopX,
        y1: 36,
        x2: stopX,
        y2: RAIL_Y + 18,
        stroke: "#fb923c",
        "stroke-width": 1.5,
        "stroke-dasharray": "4 4",
      }));
      svg.appendChild(svgEl("line", { x1: stopX, y1: RAIL_Y - 14, x2: stopX, y2: RAIL_Y + 6, stroke: "#fb923c", "stroke-width": 3 }));
      svg.appendChild(svgEl("line", { x1: stopX - 6, y1: RAIL_Y - 14, x2: stopX + 2, y2: RAIL_Y - 14, stroke: "#fb923c", "stroke-width": 2.5 }));

      // Transfer arrow
      const arrowStart = stopX + 10;
      const arrowEnd = stopX + 64;
      svg.appendChild(svgEl("line", {
        x1: arrowStart,
        y1: BODY_TOP + 38,
        x2: arrowEnd,
        y2: BODY_TOP + 38,
        stroke: "#fb923c",
        "stroke-width": 2.5,
        "stroke-dasharray": "5 4",
      }));
      svg.appendChild(svgEl("polygon", {
        points: `${arrowEnd},${BODY_TOP + 32} ${arrowEnd + 9},${BODY_TOP + 38} ${arrowEnd},${BODY_TOP + 44}`,
        fill: "#fb923c",
      }));
      const trLabel = svgEl("text", {
        x: (arrowStart + arrowEnd) / 2,
        y: BODY_TOP + 24,
        "text-anchor": "middle",
        fill: "#fed7aa",
        "font-family": "var(--font-mono)",
        "font-size": 9,
        "font-weight": 800,
      });
      trLabel.textContent = "PRZESIADKA";
      svg.appendChild(trLabel);

      // Road line for ZKA bus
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
      const busTop = BODY_TOP + 12;
      const busH = 60;
      svg.appendChild(svgEl("polygon", {
        points: `${busX},${busTop + 6} ${busX + busW - 12},${busTop + 6} ${busX + busW},${busTop + 22} ${busX + busW},${busTop + busH} ${busX},${busTop + busH}`,
        fill: "#2c180b",
        stroke: "#fb923c",
        "stroke-width": 2,
      }));
      svg.appendChild(svgEl("rect", { x: busX + 42, y: busTop, width: 48, height: 6, fill: "#7c2d12", stroke: "#fb923c", "stroke-width": 1 }));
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
      svg.appendChild(svgEl("polygon", {
        points: `${busX + busW - 22},${busTop + 14} ${busX + busW - 11},${busTop + 14} ${busX + busW - 3},${busTop + 33} ${busX + busW - 22},${busTop + 33}`,
        fill: "#0c1118",
        stroke: "#ffd166",
        "stroke-width": 1.2,
      }));
      svg.appendChild(svgEl("rect", { x: busX + 10, y: busTop + 40, width: busW - 20, height: 15, fill: "#fb923c" }));
      const busBanner = svgEl("text", {
        x: busX + busW / 2,
        y: busTop + 51,
        "text-anchor": "middle",
        fill: "#05080d",
        "font-family": "var(--font-mono)",
        "font-size": 10,
        "font-weight": 800,
      });
      busBanner.textContent = `ZKA · ${consist.zka.from.toUpperCase()} → ${consist.zka.to.toUpperCase()}`;
      svg.appendChild(busBanner);

      for (const bwx of [busX + 32, busX + busW - 32]) {
        svg.appendChild(svgEl("circle", { cx: bwx, cy: RAIL_Y - 4, r: 8, fill: "#05080d", stroke: "#fb923c", "stroke-width": 2.4 }));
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
      zkaBottomSub.textContent = `${consist.zka.from} → ${consist.zka.to}`;
      svg.appendChild(zkaBottomSub);
    }

    els.consistSvgWrap.replaceChildren(svg);

    // Build amenity legend for amenities present in this consist
    const usedAmenities = new Set();
    for (const u of units) {
      for (const a of u.amenities) {
        usedAmenities.add(a);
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
    if (consist.zka) {
      const zkaChip = document.createElement("span");
      zkaChip.className = "legend-chip";
      const dot = document.createElement("span");
      dot.className = "map-dot map-dot--zka";
      const label = document.createElement("span");
      label.textContent = `ZKA — Zastępcza Komunikacja Autobusowa (${consist.zka.from} → ${consist.zka.to})`;
      zkaChip.append(dot, label);
      legendFrag.appendChild(zkaChip);
    }
    els.consistLegend.replaceChildren(legendFrag);
  }

  /* ---------- Details Modal ---------- */

  function openDetailsModal(item, options = {}) {
    state.lastFocusedElement = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const doc = state.doc;
    const consist = options.forcedConsist !== undefined ? options.forcedConsist : resolveConsist(item);

    els.modalCarriers.replaceChildren(createCarrierBadgesGroup(item.carriers));
    els.modalStatusTag.className = `status-tag status-tag--${item.status.tone}`;
    els.modalStatusTag.textContent = item.status.label;

    if (item.isReference) {
      els.modalSourceTag.textContent = "PODGLĄD SZABLONOWY";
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
    els.modalSubtitle.textContent = consist
      ? consist.corridor
      : `Stacja pomiaru: ${item.stationName}`;

    if (options.referenceMessage) {
      els.modalReferenceBanner.textContent = options.referenceMessage;
      els.modalReferenceBanner.hidden = false;
    } else {
      els.modalReferenceBanner.textContent = "";
      els.modalReferenceBanner.hidden = true;
    }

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
      ["Przewoźnik", item.carriers.length > 0 ? item.carriers.join(", ") : EMPTY_CARRIER_LABEL],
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

    if (consist) {
      els.modalConsistMeta.textContent = consist.traction.label;
      els.modalConsistType.textContent = consist.line
        ? `KATALOG TARNÓW · LINIA ${consist.line}`
        : "KATALOG TARNÓW";

      const pillsFrag = document.createDocumentFragment();
      const tractionPill = document.createElement("span");
      tractionPill.className = "consist-pill consist-pill--traction";
      tractionPill.textContent = consist.traction.type === "locomotive"
        ? "Trakcja: Lokomotywa + wagony"
        : consist.traction.type === "dmu"
          ? "Trakcja: Spalinowy zespół trakcyjny (SZT)"
          : "Trakcja: Elektryczny zespół trakcyjny (EZT)";
      pillsFrag.appendChild(tractionPill);

      const countPill = document.createElement("span");
      countPill.className = "consist-pill";
      const unitWord = consist.traction.type === "locomotive" ? "wagonów" : "członów";
      countPill.textContent = `Liczba ${unitWord}: ${consist.cars.length} (nr: ${consist.cars.map((c) => c.number).join(", ")})`;
      pillsFrag.appendChild(countPill);

      if (consist.zka) {
        const zkaPill = document.createElement("span");
        zkaPill.className = "consist-pill consist-pill--zka";
        zkaPill.textContent = `ZKA: ${consist.zka.from} → ${consist.zka.to}`;
        pillsFrag.appendChild(zkaPill);
      }
      els.modalConsistSummary.replaceChildren(pillsFrag);
      els.modalConsistSummary.hidden = false;

      if (consist.zka) {
        els.modalZkaTitle.textContent = consist.zka.title;
        els.modalZkaDesc.textContent = consist.zka.description;
        els.modalZkaNotice.hidden = false;
      } else {
        els.modalZkaNotice.hidden = true;
      }

      els.modalConsistEmpty.hidden = true;
      els.consistStage.hidden = false;
      els.consistLegend.hidden = false;
      renderConsistSvg(consist, item.carrierCode || consist.category || "IC");

      const noteLine = consist.notes ? ` ${consist.notes}` : "";
      els.modalConsistDisclaimer.textContent =
        "Uwaga: zestawienie składu (typ trakcji, liczba i kolejność wagonów oraz udogodnienia) ma charakter " +
        "orientacyjny/szablonowy i nie pochodzi z oficjalnego, bieżącego komunikatu przewoźnika — rzeczywista " +
        "konfiguracja w danym dniu może się różnić. Dane o statusie i opóźnieniu pochodzą z monitora PKP PLK." +
        noteLine;
    } else {
      // Explicit missing-consist state (NEVER invent fake wagons)
      els.modalConsistMeta.textContent = "Dla tego kursu nie zdefiniowano szablonu składu w katalogu.";
      els.modalConsistType.textContent = "BRAK WPISU W KATALOGU";
      els.modalConsistSummary.replaceChildren();
      els.modalConsistSummary.hidden = true;

      const carrierText = item.carriers.length > 0 ? item.carriers.join(", ") : EMPTY_CARRIER_LABEL;
      els.modalConsistEmptyText.textContent =
        `Pociąg ${item.trainNumber}${item.trainName ? ` „${item.trainName}”` : ""} (przewoźnik: ${carrierText}) ` +
        `nie ma zdefiniowanego zestawienia w katalogu stacji Tarnów (${CONSIST_CATALOG.length} pociągów PKP Intercity). ` +
        "Aby uniknąć podawania zmyślonej liczby wagonów lub typu trakcji, wizualizacja składu została pominięta — " +
        "powyżej prezentujemy wyłącznie rzeczywiste dane z monitora PKP PLK.";
      els.modalConsistEmpty.hidden = false;

      if (isZkaCorridorItem(item)) {
        els.modalZkaTitle.textContent = "Informacja korytarzowa: odcinek ZKA Krosno → Zagórz";
        els.modalZkaDesc.textContent =
          "Kurs obserwowany na korytarzu jasielsko-krośnieńskim — dla wybranych relacji na odcinku Krosno – Zagórz " +
          "funkcjonuje Zastępcza Komunikacja Autobusowa (ZKA).";
        els.modalZkaNotice.hidden = false;
      } else {
        els.modalZkaNotice.hidden = true;
      }

      els.consistSvgWrap.replaceChildren();
      els.consistLegend.replaceChildren();
      els.consistStage.hidden = true;
      els.consistLegend.hidden = true;

      els.modalConsistDisclaimer.textContent =
        "Uwaga: katalog zestawień obejmuje wyłącznie wybrane, orientacyjne szablony składów (nie jest oficjalnym " +
        "komunikatem przewoźnika). Dane o statusie i opóźnieniu kursu pochodzą z monitora PKP PLK.";
    }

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

  function openCatalogEntryById(catalogId) {
    const entry = CONSIST_BY_ID.get(catalogId);
    if (!entry) {
      return;
    }

    const liveMatch = state.items.find((item) => resolveConsist(item) === entry);
    if (liveMatch) {
      openDetailsModal(liveMatch, { forcedConsist: entry });
      return;
    }

    const altMatch = entry.nameKeywords.length > 0
      ? state.items.find((item) => {
          const hay = normalizeSearch(`${item.trainNumber} ${item.trainName}`);
          return entry.nameKeywords.some((kw) => hay.includes(kw));
        })
      : null;

    const referenceItem = {
      kind: "train",
      isReference: true,
      key: `ref-${entry.id}`,
      routeKey: "",
      trainNumber: entry.displayName,
      trainName: "",
      carrierCode: entry.carriers[0] || "IC",
      carriers: entry.carriers,
      stationName: entry.corridor,
      delayMinutes: null,
      meanDelayMinutes: null,
      uniqueCourses: 0,
      delayedCourses: 0,
      cancelledCourses: 0,
      snapshotsCount: 0,
      lastRecordedAt: "",
      status: { label: "BRAK KURSU W ZRZUCIE", tone: "muted", severity: 0 },
    };

    const extraNote = altMatch
      ? ` W bieżącym zrzucie zarejestrowano inny kurs o podobnej nazwie: ${altMatch.trainNumber} (${altMatch.carrierCode || EMPTY_CARRIER_LABEL}) na stacji ${altMatch.stationName}.`
      : "";

    openDetailsModal(referenceItem, {
      forcedConsist: entry,
      referenceMessage:
        `Pociąg ${entry.displayName} nie pojawił się w bieżącym zrzucie stats.json — wyświetlono ` +
        `orientacyjny szablon składu z katalogu (Tarnów: ${entry.traction.code}, ${entry.cars.length} ` +
        `${entry.traction.type === "locomotive" ? "wag." : "czł."}${entry.zka ? " + ZKA Krosno → Zagórz" : ""}).${extraNote}`,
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
      populateCatalogPreviewSelect();
      updateFeaturedShortcuts();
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

  els.quickWetlinaBtn.addEventListener("click", () => openCatalogEntryById("ic-wetlina"));
  els.quickBieszczadyBtn.addEventListener("click", () => openCatalogEntryById("ic-bieszczady"));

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
      if (state.doc) {
        renderItems();
      } else {
        updateSortHeaders();
      }
    });
  }

  if (els.catalogPreviewSelect) {
    els.catalogPreviewSelect.addEventListener("change", () => {
      const selectedId = els.catalogPreviewSelect.value;
      if (selectedId) {
        openCatalogEntryById(selectedId);
        els.catalogPreviewSelect.value = "";
      }
    });
  }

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
