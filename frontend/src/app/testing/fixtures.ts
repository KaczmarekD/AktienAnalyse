// Beispieldaten im Format des web-api (Typen aus dem generierten Client).
import type {
  Factor,
  Instrument,
  Preview,
  PreviewRow,
  ProfileDetail,
  ProfileParamsV1Output,
  ProfileSummary,
  Ranking,
  RankingRow,
  Report,
  RunDetail,
  RunSummary,
  ScorePoint,
  Snapshot,
  ValueHistoryV1,
} from '../api/types.gen';

export function row(values: Partial<RankingRow> & Pick<RankingRow, 'symbol'>): RankingRow {
  return {
    rank: null,
    name: null,
    index: 'DAX',
    sector: null,
    passed_filter: true,
    composite_score: null,
    value_score: null,
    quality_score: null,
    value_trap_flag: false,
    value_trap_reason: null,
    market_cap: null,
    currency: 'EUR',
    ev_ebit: null,
    pb_ratio: null,
    p_fcf: null,
    shareholder_yield: null,
    net_share_issuance: null,
    roic: null,
    fcf_margin: null,
    operating_margin: null,
    net_debt_ebitda: null,
    earnings_stability: null,
    f_score: null,
    operating_accruals: null,
    cfo_assets: null,
    ...values,
  };
}

export const PARAMS: ProfileParamsV1Output = {
  value_weight: 0.6,
  min_market_cap: 300_000_000,
  min_value_factor_share: 0.5,
  min_quality_factor_share: 0.5,
  min_factor_count: 2,
  value_trap_value_threshold: 0.7,
  value_trap_quality_threshold: 0.3,
  drop_negative_value_metrics: true,
  value_factors: ['ev_ebit', 'p_fcf', 'pb', 'shareholder_yield'],
  quality_factors: [
    'earnings_stability',
    'fcf_margin',
    'net_debt_ebitda',
    'operating_margin',
    'roic',
  ],
  // F2.4 (ADR-0011): Branchenregel, abgeschaltet bis zum Profil v2
  industry_rules: false,
  industry_prefixes: ['Banks', 'Insurance', 'Capital Markets', 'Real Estate', 'REIT'],
  cost_of_capital: 0.08,
  terminal_growth: 0.02,
  // F2.3 (ADR-0011): Value-Trap-Regel mit Momentum, abgeschaltet bis zum Profil v2
  trap_momentum_rule: false,
  trap_momentum_max_rank: 0.3,
  trap_fscore_max: 3,
  // F3.1 (ADR-0011): Jahre des Reverse DCF der fundamentalen Anker
  dcf_years: 10,
};

export const RANKING: Ranking = {
  scoring_run_id: 1,
  fetch_run_id: 1,
  origin: 'live',
  created_at: '2026-10-30T22:36:21Z',
  fetched_on: '2026-10-30',
  universe_source: 'Deka',
  value_weight: 0.6,
  quality_weight: 0.4,
  // Track G (G3): Profil und Parameter des Bewertungslaufs
  profile: { id: 1, version: 3, name: 'Standard' },
  params: PARAMS,
  rows: [
    row({
      rank: 1,
      symbol: 'ALV.DE',
      name: 'Allianz',
      sector: 'Financial Services',
      composite_score: 0.777,
      value_score: 0.7,
      quality_score: 0.9,
      market_cap: 140_000_000_000,
      roic: 0.123,
    }),
    row({
      rank: 2,
      symbol: 'PAH3.DE',
      name: 'Porsche SE',
      composite_score: 0.742,
      value_score: 0.95,
      quality_score: 0.44,
    }),
    row({
      rank: 3,
      symbol: 'FNTN.DE',
      name: 'freenet',
      index: 'MDAX',
      composite_score: 0.736,
      value_score: 0.8,
      quality_score: 0.64,
      value_trap_flag: true,
      value_trap_reason: 'quality',
    }),
    row({ rank: 4, symbol: 'DBK.DE', name: 'Deutsche Bank', value_score: 0.82 }),
    row({ symbol: 'TINY.DE', name: 'Tiny', index: 'MDAX', passed_filter: false }),
  ],
};

export function run(values: Partial<RunDetail> & Pick<RunSummary, 'id'>): RunDetail {
  return {
    kind: 'batch',
    status: 'partial',
    started_at: '2026-10-30T22:31:00Z',
    finished_at: '2026-10-30T22:36:22Z',
    dry_run: false,
    force_refresh: false,
    universe_mode: 'DAX_MDAX',
    // F03: ein Abruf scheiterte, zwei Titeln fehlt nur der Composite
    universe_size: 90,
    scored_count: 87,
    failed_count: 1,
    exit_code: 0,
    app_version: '0.3.0',
    error: null,
    fetch_run_id: 1,
    scoring_run_id: 1,
    report_id: 5,
    ...values,
  };
}

export const REPORT: Report = {
  id: 5,
  run_id: 1,
  scoring_run_id: 1,
  subject: '[teilweise 89/90] Value-Screening DAX/MDAX 30.10.2026 - Top: Allianz',
  generated_at: '2026-10-30T22:36:21Z',
  csv_filename: 'value_ranking_20261030.csv',
  html: '<!DOCTYPE html><html><body><h1>Top 20</h1></body></html>',
};

function snapshot(values: Partial<Snapshot> = {}): Snapshot {
  return {
    fetch_run_id: 1,
    fetched_on: '2026-10-30',
    fetch_ok: true,
    price: 381.5,
    currency: 'EUR',
    market_cap: 140_000_000_000,
    // F2.3: 12-1-Momentum, nur für die Value-Trap-Regel
    momentum_12_1: 0.123,
    ev_ebit: null,
    pe_ratio: 14.383607,
    pb_ratio: 2.1,
    p_fcf: 9.5,
    dividend_yield: 0.045,
    shareholder_yield: 0.06,
    // F2.2: Netto-Emission, im Profil v1 abgeschaltet
    net_share_issuance: -0.021,
    roic: 0.123,
    fcf_margin: 0.15,
    operating_margin: 0.11,
    net_debt_ebitda: null,
    earnings_stability: 0.92,
    // F2.1: Bilanzqualität, im Profil v1 abgeschaltet
    f_score: 7,
    operating_accruals: -0.028,
    cfo_assets: 0.127,
    revenue_growth_5y: 0.05,
    eps_growth_5y: 0.08,
    errors: [],
    ...values,
  };
}

function point(values: Partial<ScorePoint> & Pick<ScorePoint, 'scoring_run_id'>): ScorePoint {
  return {
    created_at: '2026-10-30T22:36:21Z',
    origin: 'live',
    rank: 1,
    passed_filter: true,
    composite_score: 0.777,
    value_score: 0.7,
    quality_score: 0.9,
    value_trap_flag: false,
    value_trap_reason: null,
    ranked_count: 84, // G3: Titel mit Rang im selben Lauf
    ...values,
  };
}

export const INSTRUMENT: Instrument = {
  symbol: 'ALV.DE',
  isin: 'DE0008404005',
  name: 'Allianz',
  index: 'DAX',
  sector: 'Financial Services',
  industry: 'Insurance - Diversified',
  latest: snapshot(),
  score_history: [
    point({
      scoring_run_id: 1,
      created_at: '2026-10-23T07:40:00Z',
      rank: 3,
      composite_score: 0.71,
    }),
    point({ scoring_run_id: 2 }),
  ],
  // G3: Perzentile im jüngsten Lauf; EV/EBIT ohne Daten, Net Debt/EBITDA im Profil nicht aktiv
  factor_ranks: {
    scoring_run_id: 2,
    ranks: {
      ev_ebit: null,
      pb: 0.37,
      p_fcf: 0.9,
      shareholder_yield: 0.87,
      roic: 0.66,
      fcf_margin: 0.84,
      operating_margin: 0.5,
      earnings_stability: 0.81,
    },
  },
};

// --- Scoring-Profile (P3.3, Editor in P3.7) --------------------------------------------------

export const PROFILES: ProfileSummary[] = [
  {
    id: 1,
    name: 'Standard',
    created_at: '2026-10-31T06:30:00+00:00',
    latest_version: 2,
    active_version: 1,
  },
  {
    id: 2,
    name: 'Defensiv',
    created_at: '2026-11-01T08:00:00+00:00',
    latest_version: 1,
    active_version: null,
  },
];

export const PROFILE: ProfileDetail = {
  ...PROFILES[0],
  versions: [
    {
      version: 2,
      params: { ...PARAMS, value_weight: 0.5 },
      parent_version: 1,
      comment: 'mehr Quality',
      created_at: '2026-11-01T09:00:00+00:00',
      active: false,
    },
    {
      version: 1,
      params: PARAMS,
      parent_version: null,
      // Kommentar, wie ihn frühere Stände des Servers gespeichert haben (F34)
      comment: 'Startwerte aus ENV (VALUE_WEIGHT, QUALITY_WEIGHT, MIN_MARKET_CAP)',
      created_at: '2026-10-31T06:30:00+00:00',
      active: true,
    },
  ],
};

// Wie FACTOR_INFO in va_scoring.domain.profile (Track G, G2)
export const FACTORS: Factor[] = [
  {
    key: 'ev_ebit',
    group: 'value',
    label: 'EV/EBIT',
    better: 'low',
    hint: 'Unternehmenswert (Börsenwert plus Nettoschulden) geteilt durch den operativen Gewinn. Negative Werte zählen nicht.',
  },
  {
    key: 'pb',
    group: 'value',
    label: 'KBV',
    better: 'low',
    hint: 'Kurs-Buchwert-Verhältnis: Börsenwert geteilt durch das Eigenkapital laut Bilanz. Negative Werte zählen nicht.',
  },
  {
    key: 'p_fcf',
    group: 'value',
    label: 'Kurs/FCF',
    better: 'low',
    hint: 'Börsenwert geteilt durch den Free Cashflow, also das Geld, das nach Investitionen übrig bleibt. Schwerer zu schönen als der Gewinn.',
  },
  {
    key: 'shareholder_yield',
    group: 'value',
    label: 'Shareholder Yield',
    better: 'high',
    hint: 'Dividenden plus Aktienrückkäufe im Verhältnis zum Börsenwert: Wie viel fließt an die Aktionäre zurück?',
  },
  // F2.2 (ADR-0011): im Katalog, im Profil v1 abgeschaltet
  {
    key: 'net_share_issuance',
    group: 'value',
    label: 'Netto-Emission',
    better: 'low',
    hint: 'Veränderung der Aktienanzahl in zwölf Monaten, um Splits bereinigt. Rückkäufe senken sie, Kapitalerhöhungen und Mitarbeiteraktien erhöhen sie.',
  },
  {
    key: 'roic',
    group: 'quality',
    label: 'ROIC',
    better: 'high',
    hint: 'Return on Invested Capital: Rendite nach Steuern auf das eingesetzte Eigen- und Fremdkapital.',
  },
  {
    key: 'fcf_margin',
    group: 'quality',
    label: 'FCF-Marge',
    better: 'high',
    hint: 'Free Cashflow je Euro Umsatz.',
  },
  {
    key: 'operating_margin',
    group: 'quality',
    label: 'Operative Marge',
    better: 'high',
    hint: 'Operativer Gewinn (EBIT) je Euro Umsatz.',
  },
  {
    key: 'net_debt_ebitda',
    group: 'quality',
    label: 'Net Debt/EBITDA',
    better: 'low',
    hint: 'Nettoschulden geteilt durch den Gewinn vor Zinsen, Steuern und Abschreibungen: in wie vielen Jahren die Schulden getilgt wären.',
  },
  {
    key: 'earnings_stability',
    group: 'quality',
    label: 'Gewinnstabilität',
    better: 'high',
    hint: 'Wie wenig der Nettogewinn über die letzten fünf Geschäftsjahre schwankt. 1 heißt sehr stabil.',
  },
  // F2.1 (ADR-0011): im Katalog, im Profil v1 abgeschaltet
  {
    key: 'f_score',
    group: 'quality',
    label: 'F-Score',
    better: 'high',
    hint: 'Neun Prüfungen nach Piotroski: ob Ertrag, Cashflow, Verschuldung, Liquidität, Marge und Kapitalumschlag besser wurden und keine Aktien dazukamen. 9 ist am besten.',
  },
  {
    key: 'operating_accruals',
    group: 'quality',
    label: 'Accruals',
    better: 'low',
    hint: 'Jahresüberschuss minus operativer Cashflow, je Euro Bilanzsumme. Hohe Werte heißen: Der Gewinn steht vor allem auf dem Papier.',
  },
  {
    key: 'cfo_assets',
    group: 'quality',
    label: 'CFO/Bilanzsumme',
    better: 'high',
    hint: 'Operativer Cashflow je Euro Bilanzsumme: wie viel Geld das Geschäft im Verhältnis zum eingesetzten Vermögen erwirtschaftet.',
  },
];

function previewRow(values: Partial<PreviewRow> & Pick<PreviewRow, 'symbol'>): PreviewRow {
  return {
    name: null,
    index: 'DAX',
    passed_filter: true,
    rank: null,
    rank_active: null,
    composite_score: null,
    value_score: null,
    quality_score: null,
    value_trap_flag: false,
    value_trap_reason: null,
    value_trap_flag_active: false,
    ...values,
  };
}

export const PREVIEW: Preview = {
  scoring_run_id: 7,
  fetch_run_id: 5,
  fetched_on: '2026-10-30',
  active: { profile_id: 1, name: 'Standard', version: 1 },
  top: 20,
  entered: ['SAP.DE'],
  left: ['DBK.DE'],
  trap_changed: ['BAS.DE'],
  rows: [
    previewRow({
      symbol: 'ALV.DE',
      name: 'Allianz',
      rank: 1,
      rank_active: 1,
      composite_score: 0.78,
    }),
    previewRow({ symbol: 'SAP.DE', name: 'SAP', rank: 2, rank_active: 25, composite_score: 0.74 }),
    previewRow({
      symbol: 'BAS.DE',
      name: 'BASF',
      rank: 3,
      rank_active: 3,
      composite_score: 0.7,
      value_trap_flag: true,
      value_trap_flag_active: false,
    }),
  ],
};

// F3.2b: Wertlinie mit vier Geschäftsjahren, Linien aus Gewinn, FCF und Buchwert
const VALUE_ENDS = ['2021-12-31', '2022-12-30', '2023-12-29', '2024-12-31'];

export const VALUE_HISTORY: ValueHistoryV1 = {
  points: VALUE_ENDS.map((day, i) => ({
    fiscal_year_end: day,
    price_date: day,
    price: 10 * (i + 1),
    shares: 10,
    earnings_per_share: i + 1,
    fcf_per_share: 0.5,
    book_per_share: 10,
  })),
  lines: [
    {
      basis: 'earnings',
      multiple: 11,
      multiple_years: 4,
      values: VALUE_ENDS.map((day, i) => ({ fiscal_year_end: day, value: 11 * (i + 1) })),
    },
    {
      basis: 'fcf',
      multiple: 50,
      multiple_years: 4,
      values: VALUE_ENDS.map((day) => ({ fiscal_year_end: day, value: 25 })),
    },
    {
      basis: 'book',
      multiple: 2.5,
      multiple_years: 4,
      values: VALUE_ENDS.map((day) => ({ fiscal_year_end: day, value: 25 })),
    },
  ],
  decomposition: {
    start: '2021-12-31',
    end: '2024-12-31',
    years: 3.0,
    total: 0.08,
    dividends: 0.03,
    earnings_growth: 0.04,
    share_count: 0.01,
    valuation: 0.0,
  },
  closes: [
    { day: '2021-12-31', close: 10 },
    { day: '2022-12-30', close: 20 },
    { day: '2023-06-30', close: 25 },
    { day: '2023-12-29', close: 30 },
    { day: '2024-12-31', close: 40 },
  ],
};
