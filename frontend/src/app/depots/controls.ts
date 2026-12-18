// Tooltips und feste Texte der Depot-Seiten (D3.6). Eigene Datei wie shared/auth/controls.ts:
// Sie gehört zu den Ansichten, nicht ins Start-Bundle.

export const DEPOT_CONTROLS = {
  create: 'Legt ein neues Depot oder eine Beobachtungsliste an.',
  open: 'Öffnet das Depot mit allen Positionen, dem Verlauf und der Datei.',
  showArchived:
    'Zeigt auch archivierte Depots. Sie sind schreibgeschützt, bis du sie wiederherstellst.',
  archived:
    'Archiviert: schreibgeschützt, in der Liste nur mit „Archivierte zeigen“. Gelöscht ist nichts.',
  kindDepot: 'Wertpapiere mit Menge und Kasse. Das Depot hat einen Wert.',
  kindWatchlist: 'Wertpapiere ohne Menge, nur zum Beobachten. Sie hat keinen Wert.',
  cancel: 'Schließt den Dialog, ohne etwas zu ändern.',
  confirmCreate: 'Legt das Depot an und öffnet es.',
  confirmCreateWatchlist: 'Legt die Beobachtungsliste an und öffnet sie.',
  // F22: die Felder im Dialog „Neues Depot“
  depotName: 'Eigener Name, höchstens 100 Zeichen, etwa „DKB“ oder „Ideen“.',
  depotKind:
    'Ein Depot hat Mengen, Einstand und Kasse und damit einen Wert, eine Beobachtungsliste nur Wertpapiere. Die Art bleibt, wie sie angelegt ist.',
  depotDescription: 'Eigene Beschreibung, höchstens 500 Zeichen. Sie steht unter dem Namen.',
  confirmRename: 'Speichert Name und Beschreibung.',
  edit: 'Positionen und Kasse ändern. Gespeichert wird ein neuer Depotstand, der alte bleibt.',
  editWatchlist:
    'Wertpapiere und Notizen ändern. Gespeichert wird ein neuer Stand, der alte bleibt.',
  rename: 'Name und Beschreibung ändern.',
  renameBlocked: 'Das Depot ist archiviert und schreibgeschützt. Erst wiederherstellen.',
  archive: 'Archiviert das Depot. Es wird schreibgeschützt, gelöscht wird nichts.',
  restore: 'Holt das Depot aus dem Archiv zurück, danach lässt es sich wieder ändern.',
  archiveConfirm: 'Archiviert das Depot. Du kannst es jederzeit wiederherstellen.',
  archiveCancel: 'Lässt das Depot, wie es ist.',
  save: 'Speichert die Positionen und die Kasse als neuen Depotstand.',
  saveWatchlist: 'Speichert die Wertpapiere und Notizen als neuen Stand der Beobachtungsliste.',
  cash: 'Guthaben auf dem Verrechnungskonto in Euro, im Dispo mit Minus. Es zählt zum Wert des Depots.',
  saveBlocked: 'Erst die markierten Felder korrigieren.',
  discard: 'Verwirft deine Änderungen und zeigt wieder den gespeicherten Stand.',
  reload: 'Lädt den neuesten Depotstand. Deine Änderungen gehen dabei verloren.',
  remove: 'Entfernt die Position aus dem Depot.',
  add: 'Fügt das Wertpapier dem Depot hinzu.',
  addDisabled: 'Ohne ISIN lässt sich das Wertpapier nicht hinzufügen. Suche nach ISIN oder WKN.',
  addPresent: 'Das Wertpapier steht schon im Depot.',
  noIsin:
    'Treffer ohne ISIN kommen aus der Namenssuche und lassen sich nicht hinzufügen. Suche nach ISIN oder WKN.',
  search: 'Sucht nach ISIN, WKN, Name oder Symbol; ab drei Zeichen.',
  unit: 'Stück; bei Anleihen der Nennwert in Euro.',
  csv: 'Lädt die Positionen des neuesten Depotstands als CSV-Datei im eigenen Format herunter.',
  chooseFile:
    'Wählt eine Datei im eingestellten Format und zeigt den Abgleich. Gespeichert wird erst mit „Übernehmen“.',
  apply: 'Übernimmt die Datei als neuen Depotstand. Die Kasse bleibt, wie sie ist.',
  applyWatchlist: 'Übernimmt die Datei als neuen Stand der Beobachtungsliste.',
  applyBlocked: 'Erst die abgelehnten Zeilen in der Datei korrigieren und sie neu wählen.',
  cancelImport: 'Verwirft den Abgleich, ohne etwas zu speichern.',
} as const;

/** Warum eine Position keinen Wert hat (``missing`` der API). */
export const MISSING_VALUE = {
  price: {
    label: 'Kurs fehlt',
    tip: 'Noch kein Schlusskurs. Den holt der Kursabruf an Handelstagen abends, siehe unter der Tabelle.',
  },
  fx: {
    label: 'Währungskurs fehlt',
    tip: 'Der Kurs ist in fremder Währung, und der Kurs zum Euro fehlt noch.',
  },
  unit: {
    label: 'Einheit passt nicht',
    tip: 'Der Kurs ist je Stück, die Menge ein Nennwert, oder umgekehrt. Prüfe die Einheit.',
  },
} as const;

/**
 * F02: warum Kurse fehlen und wann sie kommen, sichtbar unter den Positionen. Der Zeitplan ist
 * `PRICE_SCHEDULE` der NAS, Standard 22:30 Uhr montags bis freitags.
 */
export const PRICE_NOTE =
  'Kurse holt der Kursabruf montags bis freitags abends (Standard 22:30 Uhr), für alle Wertpapiere in Depots. Ein neues Wertpapier hat seinen ersten Kurs nach dem nächsten Abruf. Fehlt er danach noch, liefert die Kursquelle keinen; Anleihen gibt es nur aus der Kursliste der Bundesbank.';

/** F13: die eigene Notiz einer Position in der Positionsansicht (DEP-11). */
export const NOTE_TIP = 'Eigene Notiz zur Position, etwa der Kaufgrund. Ändern unter „Bearbeiten“.';

/** D4.2: Woher die Scores einer Aktie kommen (``reference`` der API). */
export const SCORE_REFERENCE = {
  universe: {
    label: 'DAX/MDAX',
    tip: 'Titel des Rankings: dieselben Scores wie dort. Der Name führt ins Titel-Detail.',
  },
  below_size_filter: {
    label: 'unter dem Größenfilter',
    tip: 'Titel aus DAX/MDAX, zu klein für das Ranking. Eingeordnet, als stünde er allein dabei. Der Name führt ins Titel-Detail.',
  },
  outside: {
    label: 'außerhalb DAX/MDAX',
    tip: 'Eingeordnet in DAX/MDAX: die Ränge, die die Aktie dort hätte. Die übrigen Titel bleiben, wie sie sind.',
  },
} as const;

/** D4.2: Warum eine Aktie keinen Composite hat (``reason`` der API). */
export const SCORE_REASON = {
  no_quality: { label: 'ohne Quality', tip: 'Es fehlen Quality-Kennzahlen, etwa bei Banken.' },
  no_value: { label: 'ohne Value', tip: 'Es fehlen Value-Kennzahlen.' },
  no_data: { label: 'ohne Daten', tip: 'Es fehlen Value- und Quality-Kennzahlen.' },
} as const;

/** D4.2: Tooltip, wenn eine Position keine Scores hat. */
export const NO_SCORE =
  'Scores gibt es für Aktien, sobald ein Bewertungslauf sie kennt. ETFs und Anleihen haben keine.';

/** D4.5: Tooltips und Texte der Analyse (docs/architecture/depot/analyse.md, Abschnitt Depot). */
export const ANALYSIS = {
  section:
    'Aus dem neuesten Depotstand, den letzten Kursen, dem jüngsten Bewertungslauf und den Stammdaten, bei jedem Aufruf neu gerechnet. Anteile beziehen sich auf den Wert des Depots.',
  noData: 'keine Daten',
  quality:
    'Wertgewichtet über die Aktien mit Score, eingeordnet in DAX/MDAX. Positionen ohne Score zählen nicht mit.',
  composite: 'Composite der Aktien, gewichtet mit ihrem Wert. 0 bis 1, höher ist besser.',
  value: 'Value-Score der Aktien, gewichtet mit ihrem Wert.',
  qualityScore: 'Quality-Score der Aktien, gewichtet mit ihrem Wert.',
  covered: 'Anteil am Wert der Aktien, für den es einen Composite gibt.',
  valueTraps: 'Zahl der Aktien mit Verdacht auf eine Value-Falle.',
  quintile:
    'Fünftel von DAX/MDAX nach Composite-Perzentil: oberstes = besser als vier Fünftel der Titel.',
  quintileCount: 'Zahl der Aktien in diesem Fünftel.',
  quintileWeight: 'Anteil am Wert der Aktien mit Perzentil.',
  fund: 'ETF im Depot.',
  fundScore:
    'Composite der Positionen des ETF, gewichtet mit ihrem Anteil. Erst ab 50 % bewertetem Gewicht.',
  fundCovered: 'Anteil des ETF, dessen Positionen einen Composite haben.',
  allocation:
    'Verteilung des Depots. Sektor und Land mit Durchschau durch die ETFs, soweit ihre Stammdaten sie nennen.',
  assetClass: 'Aktien, ETFs, Anleihen und Kasse.',
  currency: 'Währung der Wertpapiere; bei ETFs die Fondswährung, nicht die ihrer Positionen.',
  sector: 'Sektor der Aktien; bei ETFs nach ihren Stammdaten.',
  country: 'Land der Aktien und Anleihen nach ISIN (Sitz); bei ETFs nach ihren Stammdaten.',
  share: 'Anteil am Wert des Depots.',
  amount: 'Wert in Euro.',
  concentration: 'Wie stark das Depot an einzelnen Titeln hängt, mit Durchschau durch die ETFs.',
  largest: 'Titel mit dem größten Anteil, direkt gehalten und in ETFs zusammen.',
  top: 'Anteil der fünf größten Titel zusammen.',
  effective:
    'Effektive Zahl der Positionen: 1 / Summe der quadrierten Gewichte. Ein ETF zählt als eine.',
  lowerBound:
    'Mindestens: Ein ETF nennt nur seine größten Positionen oder keine, der Rest fehlt in der Rechnung.',
  costs: 'Laufende Kosten der ETFs aus ihrer TER.',
  ter: 'TER (Total Expense Ratio): laufende Kosten eines ETF in Prozent pro Jahr, gewichtet mit dem Wert.',
  runningCosts: 'Wert der ETFs mal TER: so viel kosten sie etwa im Jahr.',
  costsCovered: 'Anteil am Wert der ETFs, für den eine TER bekannt ist.',
  bonds:
    'Kennzahlen der Anleihen zum letzten Kurs, jährlicher Kupon nach ACT/ACT ICMA wie bei Bundesanleihen.',
  ytm: 'Rendite bis Fälligkeit pro Jahr, gewichtet mit dem Wert.',
  duration:
    'Modifizierte Duration in Jahren: um wie viel Prozent der Kurs etwa fällt, wenn die Rendite um einen Prozentpunkt steigt.',
  bondsCovered: 'Anteil am Wert der Anleihen, für den es eine Rendite gibt.',
  bond: 'Anleihe im Depot.',
  nextCoupon: 'Nächster Kupontermin.',
  bondNote: 'Warum es keine Rendite gibt.',
  maturity: 'Jahr der Fälligkeit.',
  maturityValue: 'Wert der Anleihen, die in diesem Jahr fällig werden.',
  data: 'Woher die Zahlen kommen und wie alt sie sind.',
  valued: 'Positionen mit Kurs von allen Positionen. Ohne Kurs zählt eine Position nicht mit.',
  lookThrough: 'Anteil am Wert der ETFs, deren Positionen bekannt sind.',
  oldestPrice: 'Ältester Kurs, der in die Analyse eingeht.',
  oldestScore: 'Datenstand des ältesten Bewertungslaufs der Aktien.',
  oldestFund: 'Ältester Stand der ETF-Daten.',
  watchlist: 'Eine Beobachtungsliste hat keine Mengen und damit keine Analyse.',
} as const;

/** D4.5: Anlageklassen und Schlüssel ohne Zuordnung der Allokation. */
export const SLICE = {
  equity: 'Aktien',
  etf: 'ETFs',
  bond: 'Anleihen',
  other: 'Sonstige',
  cash: 'Kasse',
  bonds: 'Anleihen',
  unknown: 'ohne Angabe',
  no_look_through: 'ohne Durchschau',
} as const satisfies Record<string, string>;

/** D4.5: Warum eine Anleihe keine Rendite hat (``special`` der API). */
export const BOND_SPECIAL: Record<string, string> = {
  floating: 'variabel verzinst',
  convertible: 'Wandelanleihe',
  perpetual: 'ohne Fälligkeit',
  no_terms: 'ohne Kupon in den Stammdaten',
  matured: 'fällig',
  out_of_range: 'Kurs unplausibel',
};

const regions = new Intl.DisplayNames(['de'], { type: 'region' });

/** Land aus dem ISO-Code (ISIN-Präfix); XS = internationale Anleihe, Unbekanntes bleibt. */
export function countryName(code: string): string {
  if (code in SLICE) {
    return SLICE[code as keyof typeof SLICE];
  }
  if (code === 'XS') {
    return 'international';
  }
  if (!/^[A-Z]{2}$/.test(code)) {
    return code;
  }
  try {
    return regions.of(code) ?? code;
  } catch {
    return code;
  }
}

/** D5.4: Tooltips und Texte der Hinweise (docs/architecture/depot/analyse.md, Abschnitt Hinweise). */
export const HINTS = {
  section:
    'Beobachtungen aus festen Regeln zum neuesten Depotstand, neu gerechnet nach jedem Depotstand und nach neuen Kursen, Scores oder Stammdaten.',
  disclaimer:
    'Hinweise sind Beobachtungen, keine Anlageempfehlung. Sie nennen, was du prüfen kannst; was du kaufst oder verkaufst, entscheidest du selbst.',
  noRun: 'Noch keine Hinweise: Für die Rechnung fehlen Kurse oder Stammdaten.',
  empty: 'Keine offenen Hinweise.',
  measured: 'Gemessener Wert zum Datenstand.',
  threshold: 'Ab diesem Wert entsteht der Hinweis. Einstellbar unter „Schwellen“.',
  asOf: 'Datenstand: so alt sind die Zahlen hinter dem Hinweis höchstens.',
  approach: 'Was du prüfen kannst.',
  ack: 'Blendet den Hinweis aus, bis er schwerer wird oder sich der Wert deutlich verschlechtert.',
  acknowledged:
    'Zur Kenntnis genommen. Wird der Hinweis schwerer oder der Wert deutlich schlechter, erscheint er wieder.',
  showAcknowledged: 'Zeigt die Hinweise, die du zur Kenntnis genommen hast.',
  hideAcknowledged: 'Blendet die zur Kenntnis genommenen Hinweise wieder aus.',
  resolved: 'Seit dem vorigen Stand erledigt: Die Regel greift nicht mehr.',
  thresholds: 'Schwellen der Hinweise für dieses Depot einstellen und Regeln abschalten.',
  target: 'Zielallokation je Anlageklasse festlegen. Weicht das Depot ab, gibt es einen Hinweis.',
  readonly: 'Das Depot ist archiviert und schreibgeschützt. Erst wiederherstellen.',
} as const;

/** D5.4: Schwere eines Hinweises (HIN-02). */
export const SEVERITY = {
  critical: { label: 'Kritisch', tip: 'Deutlich über der Schwelle: zuerst prüfen.' },
  warning: { label: 'Warnung', tip: 'Über der Schwelle: bald prüfen.' },
  info: { label: 'Info', tip: 'Zur Information: im Blick behalten.' },
} as const;

/** D5.4: Status eines Hinweises gegen den vorigen Stand (HIN-03). */
export const HINT_STATUS = {
  new: { label: 'neu', tip: 'Seit der vorigen Analyse neu.' },
  existing: { label: 'besteht', tip: 'Bestand schon bei der vorigen Analyse.' },
  resolved: {
    label: 'erledigt',
    tip: 'Seit der vorigen Analyse erledigt: Die Regel greift nicht mehr.',
  },
} as const;

/** Einheit einer Schwelle und des Messwerts ihrer Regel. */
export type HintUnit = 'share' | 'points' | 'percent' | 'score' | 'mio' | 'days' | 'tradingDays';

/** Was hinter einer Zahl der Einheit steht; Anteile und Punkte gibt man in Prozent ein. */
export const HINT_UNIT: Record<HintUnit, string> = {
  share: '%',
  points: 'Prozentpunkte',
  percent: '%',
  score: '',
  mio: 'Mio. €',
  days: 'Tage',
  tradingDays: 'Handelstage',
};

/** Eine Schwelle der Hinweise (``HintParamsV1``) mit Regel, Beschriftung, Einheit und Grenzen. */
export interface Threshold {
  rule: string;
  field: ThresholdField;
  label: string;
  unit: HintUnit;
  /** Grenzen in der Einheit der Eingabe; die untere ist ausgeschlossen, außer bei ganzen Zahlen */
  min: number;
  max: number;
}

export type ThresholdField =
  | 'k01_warning'
  | 'k01_critical'
  | 'k02_top5'
  | 'k03_sector'
  | 'k04_country'
  | 'k05_foreign_currency'
  | 'k06_issuer'
  | 'a01_deviation'
  | 'a02_cash'
  | 'q02_percentile'
  | 'q03_drop'
  | 'q04_quality'
  | 'e01_ter'
  | 'e02_overlap'
  | 'e03_fund_size'
  | 'b01_days'
  | 'b02_price'
  | 'b03_maturity_year'
  | 'd01_trading_days'
  | 'd02_bank_days'
  | 'n01_days'
  | 'n02_days';

const SHARE = { unit: 'share', min: 0, max: 100 } as const;

/** D5.4: die einstellbaren Schwellen je Regel (HIN-04), Grenzen wie in ``HintParamsV1``. */
export const THRESHOLDS: readonly Threshold[] = [
  { rule: 'HIN-K01', field: 'k01_warning', label: 'Warnung über', ...SHARE },
  { rule: 'HIN-K01', field: 'k01_critical', label: 'kritisch über', ...SHARE },
  { rule: 'HIN-K02', field: 'k02_top5', label: 'über', ...SHARE },
  { rule: 'HIN-K03', field: 'k03_sector', label: 'über', ...SHARE },
  { rule: 'HIN-K04', field: 'k04_country', label: 'über', ...SHARE },
  { rule: 'HIN-K05', field: 'k05_foreign_currency', label: 'über', ...SHARE },
  { rule: 'HIN-K06', field: 'k06_issuer', label: 'über', ...SHARE },
  { rule: 'HIN-A01', field: 'a01_deviation', label: 'über', unit: 'points', min: 0, max: 100 },
  { rule: 'HIN-A02', field: 'a02_cash', label: 'über', ...SHARE },
  { rule: 'HIN-Q02', field: 'q02_percentile', label: 'Perzentil bis', ...SHARE },
  { rule: 'HIN-Q03', field: 'q03_drop', label: 'gefallen um', unit: 'points', min: 0, max: 100 },
  { rule: 'HIN-Q04', field: 'q04_quality', label: 'Score bis', unit: 'score', min: 0, max: 1 },
  { rule: 'HIN-E01', field: 'e01_ter', label: 'über', unit: 'percent', min: 0, max: 5 },
  { rule: 'HIN-E02', field: 'e02_overlap', label: 'ab', ...SHARE },
  { rule: 'HIN-E03', field: 'e03_fund_size', label: 'unter', unit: 'mio', min: 0, max: 100000 },
  { rule: 'HIN-B01', field: 'b01_days', label: 'in weniger als', unit: 'days', min: 1, max: 3650 },
  { rule: 'HIN-B02', field: 'b02_price', label: 'unter', unit: 'percent', min: 0, max: 200 },
  { rule: 'HIN-B03', field: 'b03_maturity_year', label: 'über', ...SHARE },
  {
    rule: 'HIN-D01',
    field: 'd01_trading_days',
    label: 'älter als',
    unit: 'tradingDays',
    min: 1,
    max: 60,
  },
  // D9.3b: Alter des Stands von der Bank
  { rule: 'HIN-D02', field: 'd02_bank_days', label: 'älter als', unit: 'days', min: 1, max: 365 },
  // D6.4: Zeitraum der News in Tagen
  { rule: 'HIN-N01', field: 'n01_days', label: 'in den letzten', unit: 'days', min: 1, max: 90 },
  { rule: 'HIN-N02', field: 'n02_days', label: 'in den letzten', unit: 'days', min: 1, max: 365 },
];

/** D5.4: Texte des Dialogs „Schwellen“. */
export const THRESHOLD_DIALOG = {
  intro:
    'Ab welchem Wert ein Hinweis entsteht. Gilt nur für dieses Depot; jede Änderung legt eine neue Version an.',
  rule: 'Regel des Katalogs mit ihrer Gruppe.',
  value: 'Schwelle in der genannten Einheit. Anteile in Prozent.',
  enabled: 'Abgeschaltete Regeln ergeben keine Hinweise.',
  toggle: 'Schaltet die Regel für dieses Depot an oder ab.',
  defaults:
    'Setzt alle Schwellen auf die Standardwerte, schaltet alle Regeln an und die Prüfkandidaten aus.',
  candidates:
    'Zeigt zu Aktien mit Value-Trap-Verdacht oder im unteren Fünftel bis zu drei Titel aus DAX/MDAX zum Vergleich. Standard: aus.',
  save: 'Speichert die Schwellen als neue Version und rechnet die Hinweise neu.',
  reload: 'Lädt die neueste Version. Deine Änderungen gehen dabei verloren.',
  loading: 'Lädt die Schwellen …',
  unavailable: 'Die Schwellen sind nicht geladen. Den Dialog schließen und später neu öffnen.',
} as const;

/** D5.5: Prüfkandidaten (HIN-06) zu Aktien mit HIN-Q01 oder HIN-Q02. */
export const COMPARISON = {
  rules: ['HIN-Q01', 'HIN-Q02'] as readonly string[],
  show: 'Zeigt bis zu drei Titel aus DAX/MDAX im selben Sektor mit höherem Composite.',
  hide: 'Blendet die Titel zum Vergleich wieder aus.',
  heading: 'Zum Vergleich im selben Sektor',
  note: 'Dieselben Werte wie im Ranking, nur gefiltert: selber Sektor, höherer Composite, ohne Value-Trap-Verdacht, nicht schon im Depot. Keine Empfehlung, etwas zu tauschen.',
  empty: 'Kein Titel im selben Sektor mit höherem Composite.',
  title: 'Öffnet das Titel-Detail mit allen Kennzahlen.',
  rank: 'Rang im Ranking desselben Bewertungslaufs.',
  failed: 'Der Vergleich ließ sich nicht laden. Ist der Server erreichbar?',
} as const;

/** D6.5: Art einer Meldung, wie im Contract (NEWS-02). */
export type NewsKind = 'adhoc' | 'directors_dealings' | 'voting_rights' | 'company' | 'press';

/** D6.5: Arten der Meldungen mit Beschriftung und Erklärung (NEWS-02). */
export const NEWS_KIND: Record<NewsKind, { label: string; tip: string }> = {
  adhoc: {
    label: 'Ad-hoc',
    tip: 'Pflichtmitteilung über eine Insiderinformation, die den Kurs bewegen kann.',
  },
  directors_dealings: {
    label: 'Eigengeschäfte',
    tip: 'Führungskräfte haben Geschäfte in der Aktie gemeldet.',
  },
  voting_rights: {
    label: 'Stimmrechte',
    tip: 'Meldung über eine Beteiligung oberhalb einer Schwelle.',
  },
  company: {
    label: 'Unternehmen',
    tip: 'Meldung des Unternehmens über einen Verbreiter wie Business Wire.',
  },
  press: { label: 'Presse', tip: 'Bericht oder Kommentar eines Mediums.' },
};

/** D6.5: Zeiträume im Filter der News; leer: alle gespeicherten. */
export type NewsPeriod = '' | '7' | '30' | '90';
export const NEWS_PERIODS: readonly { value: NewsPeriod; label: string }[] = [
  { value: '', label: 'alle' },
  { value: '7', label: '7 Tage' },
  { value: '30', label: '30 Tage' },
  { value: '90', label: '90 Tage' },
];

/** D6.5: Texte des Bereichs „News“ (NEWS-07, NEWS-08). */
export const NEWS = {
  fresh:
    'Meldungen, die seit deinem letzten Besuch eingegangen sind. Beim Öffnen gilt alles als gesehen.',
  kind: 'Nur Meldungen dieser Art.',
  security: 'Nur Meldungen zu diesem Wertpapier des Depots.',
  source: 'Nur Meldungen dieser Quelle.',
  period: 'Nur Meldungen, die in diesem Zeitraum veröffentlicht wurden.',
  search:
    'Öffnet die Suche von Google News zu diesem Wertpapier im Browser. Der Server ruft sie nicht ab.',
  empty: 'Keine News zu den Positionen. Neue kommen alle vier Stunden zwischen 6 und 22 Uhr.',
  noMain: 'Keine Meldung hat eine Position als Hauptthema.',
  showMentions:
    'Zeigt Meldungen, die eine Position nur nebenbei erwähnen, etwa einen Vergleich vieler Titel.',
  hideMentions: 'Blendet die Erwähnungen wieder aus.',
  new: 'Seit deinem letzten Besuch eingegangen.',
  link: 'Öffnet die Meldung bei der Quelle in einem neuen Tab.',
  nameMatch: 'Nur über den Namen des Unternehmens zugeordnet; kann ein anderes Unternehmen meinen.',
} as const;

/** D5.4: Texte des Dialogs „Zielallokation“ (DEP-10). */
export const TARGET_DIALOG = {
  intro:
    'Wie sich der Wert des Depots auf die Anlageklassen verteilen soll, zusammen 100 %. Leer: ohne Ziel.',
  share: 'Ziel-Anteil am Wert des Depots in Prozent.',
  sum: 'Summe der Ziele. Sie muss 100 % ergeben.',
  clear: 'Leert alle Felder. Gespeichert heißt das: ohne Zielallokation.',
  save: 'Speichert die Zielallokation als neue Version und rechnet die Hinweise neu.',
  loading: 'Lädt die Zielallokation …',
  unavailable: 'Die Zielallokation ist nicht geladen. Den Dialog schließen und später neu öffnen.',
} as const;

/** Anlageklassen der Zielallokation in ihrer Reihenfolge. */
export const TARGET_CLASSES = ['equity', 'etf', 'bond', 'other', 'cash'] as const;

/** Meldung einer abgelehnten Anfrage (FastAPI: detail als Text oder Liste). */
export function detailOf(error: unknown): string | undefined {
  const detail = (error as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string') {
    return detail;
  }
  if (Array.isArray(detail)) {
    return detail.map((item) => String((item as { msg?: unknown }).msg ?? '')).join('; ');
  }
  return undefined;
}

/** Herkunft eines Depotstands. */
export const SOURCE = {
  manual: 'von Hand',
  import: 'aus einer Datei',
  bank: 'von der Bank',
} as const;

/** Bereich „Bank“ eines verknüpften Depots (D9.4b). */
export const BANK_PANEL = {
  fetch:
    'Den Bestand jetzt bei der Bank abrufen, mit PIN und Freigabe in der App der Bank. Er wird hier ein neuer Depotstand.',
  cashOff: 'aus – bleibt, wie sie im Depot steht',
  unavailable: 'Die Bankanbindung ist gerade nicht erreichbar.',
  gone: 'Die Bankverbindung gibt es nicht mehr. Lösen geht bei den Bankverbindungen.',
  ended:
    'Die Bankverbindung ist beendet; von ihr kommen keine Depotstände mehr. Lösen geht bei den Bankverbindungen.',
  archived: 'Das Depot ist archiviert. Abrufen geht wieder, sobald es wiederhergestellt ist.',
} as const;

/** D9.6: Ab so vielen nicht erkannten Zeilen klappt der Bereich „Bank“ sie ein. */
export const REJECTED_FOLD = 3;

/** Das eigene Format der Datei (D3.5); es braucht depot-gateway nicht. */
export const OWN_FORMAT = 'Eigenes Format (CSV)';

/**
 * Wo das Programm die Datei eines fremden Formats ausgibt, je ID des Datei-Adapters von
 * depot-gateway (D8.5). Ein Adapter ohne Eintrag zeigt seinen Namen.
 */
export const FILE_FORMATS: Readonly<Record<string, string>> = {
  'file-portfolio-performance':
    'Vermögensaufstellung aus Portfolio Performance: Berichte → Vermögensaufstellung → „Daten exportieren“ als CSV.',
};

/** Texte zur Datei in fremdem Format (D8.5). */
export const IMPORT_TEXT = {
  withCost: 'Übernommen werden ISIN, Bestand und Einstand; Notizen und Kasse bleiben wie im Depot.',
  withoutCost:
    'Übernommen werden ISIN und Bestand; Einstand, Notizen und Kasse bleiben wie im Depot.',
  sourcesUnavailable: 'Andere Formate sind gerade nicht erreichbar, das eigene Format geht.',
  gatewayUnavailable:
    'Andere Formate sind gerade nicht erreichbar. Das eigene Format geht weiterhin.',
  adapterFailed: 'Die Datei ließ sich in diesem Format nicht lesen. Ist es das richtige Format?',
  warnings: 'Anmerkungen zur Datei',
} as const;

/** Status einer ISIN im Abgleich einer Datei. */
export const IMPORT_STATUS = {
  new: { label: 'neu', tip: 'Steht in der Datei, aber noch nicht im Depot.' },
  changed: { label: 'geändert', tip: 'Menge, Einstand, Einheit oder Notiz ändern sich.' },
  unchanged: { label: 'gleich', tip: 'Steht unverändert im Depot und in der Datei.' },
  removed: {
    label: 'entfällt',
    tip: 'Steht im Depot, aber nicht in der Datei. Die Position entfällt.',
  },
} as const;

/** Einheit einer Menge. */
export const UNIT = { pieces: 'Stück', nominal: 'Nennwert' } as const;

/** Art eines Depots. */
export const KIND = { depot: 'Depot', watchlist: 'Beobachtungsliste' } as const;

/**
 * Eine Zahl aus einem Eingabefeld (Dezimalkomma, Tausenderpunkte erlaubt) als Text für die API
 * ("1.500,25" → "1500.25"). Leer ergibt null, keine Zahl undefined. `signed` erlaubt ein Minus,
 * etwa für eine Kasse im Dispo.
 */
export function parseAmount(text: string, signed = false): string | null | undefined {
  const value = text.trim().replace(/\s/g, '');
  if (value === '') {
    return null;
  }
  const normal = value.includes(',') ? value.replace(/\./g, '').replace(',', '.') : value;
  const pattern = signed ? /^-?\d+(\.\d+)?$/ : /^\d+(\.\d+)?$/;
  return pattern.test(normal) ? normal : undefined;
}

/** Eine Zahl der API für ein Eingabefeld: ohne Nullen am Ende, mit Dezimalkomma ("12.50" → "12,5"). */
export function toInput(value: string | number | null | undefined): string {
  if (value == null || value === '') {
    return '';
  }
  let text = String(value);
  if (text.includes('.')) {
    text = text.replace(/0+$/, '').replace(/\.$/, '');
  }
  return text.replace('.', ',');
}
