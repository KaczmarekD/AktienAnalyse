// Titel-Detail (P3.7, neu gestaltet mit Track G, G5): Warum steht dieser Titel dort, wo er steht?
import { Clipboard } from '@angular/cdk/clipboard';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatSnackBar } from '@angular/material/snack-bar';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { vi } from 'vitest';

import { RankingLink } from '../shared/ranking-link';
import { apiTestingProviders, query, respond, text } from '../testing/api';
import { FACTORS, INSTRUMENT, RANKING, VALUE_HISTORY } from '../testing/fixtures';
import {
  abbreviationsWithoutExplanation,
  controlsWithoutTooltip,
  headersWithoutScope,
} from '../testing/tooltips';
import { InstrumentPage } from './instrument-page';

const URL = '/api/v1/instruments/ALV.DE';
const VALUES = '/api/v1/instruments/ALV.DE/value-history';
const LATEST = '/api/v1/ranking/latest';
const FACTORS_URL = '/api/v1/scoring/factors';

type Fixture = ComponentFixture<InstrumentPage>;

function render(symbol: string): Fixture {
  TestBed.configureTestingModule({ providers: apiTestingProviders() });
  const fixture = TestBed.createComponent(InstrumentPage);
  fixture.componentRef.setInput('symbol', symbol);
  return fixture;
}

async function loaded(
  instrument = INSTRUMENT,
  values: object = VALUE_HISTORY,
  valuesStatus = 200,
): Promise<Fixture> {
  const fixture = render('ALV.DE');
  await respond(fixture, URL, instrument);
  await respond(fixture, LATEST, RANKING);
  await respond(fixture, FACTORS_URL, FACTORS);
  // F3.2b: die Wertlinie kommt per Request/Reply von market-data
  await respond(fixture, VALUES, values, valuesStatus);
  return fixture;
}

function plain(element: Element | undefined): string {
  return (element?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function tooltip(fixture: Fixture, element: Element | undefined): string | undefined {
  return fixture.debugElement
    .queryAll(By.directive(MatTooltip))
    .find((debug) => debug.nativeElement === element)
    ?.injector.get(MatTooltip)
    .message.replace(/\s/g, ' ');
}

describe('InstrumentPage', () => {
  it('shows name, symbol, ISIN, index, sector in German and industry', async () => {
    const content = text(await loaded());
    for (const part of [
      'Allianz',
      'ALV.DE',
      'DE0008404005',
      'DAX',
      'Finanzen',
      'Insurance - Diversified',
    ]) {
      expect(content).toContain(part);
    }
  });

  it('copies the ISIN and confirms it', async () => {
    const fixture = await loaded();
    const copy = vi.spyOn(TestBed.inject(Clipboard), 'copy').mockReturnValue(true);
    const snack = vi.spyOn(TestBed.inject(MatSnackBar), 'open');
    const button = query<HTMLButtonElement>(fixture, 'button[data-action="copy-isin"]')[0];
    expect(button.getAttribute('aria-label')).toBe('ISIN kopieren');
    button.click();
    expect(copy).toHaveBeenCalledWith('DE0008404005');
    expect(snack.mock.calls[0][0]).toBe('ISIN kopiert');
  });

  it('sums up rank, composite, value and quality in cards from the newest scoring', async () => {
    const fixture = await loaded();
    const card = (name: string) => plain(query(fixture, `[data-card="${name}"]`)[0]);
    expect(card('rank')).toContain('1 von 84');
    expect(card('rank')).toContain('2 seit 23.10.2026');
    expect(card('composite')).toContain('0,78');
    expect(card('composite')).toContain('60 % Value, 40 % Quality');
    expect(card('value')).toContain('0,70');
    expect(card('value')).toContain('aus 3 von 4 Value-Faktoren');
    expect(card('quality')).toContain('0,90');
  });

  it('groups the figures into valuation, quality, market and growth, and anchors', async () => {
    const fixture = await loaded();
    const headings = query(fixture, 'app-section h3').map((h) => plain(h));
    // F3.2a: die fundamentalen Anker als vierter Abschnitt, F3.2b: darunter die Wertlinie
    expect(headings).toEqual([
      'Bewertung (Value)',
      'Qualität (Quality)',
      'Markt und Wachstum',
      'Fundamentale Anker',
      'Kurs und Wert',
      'Renditezerlegung',
      'Geschäftsjahre',
    ]);
    const valuation = plain(query(fixture, 'app-section')[0]);
    expect(valuation).toContain('Nur zur Information');
    expect(valuation).toContain('KGV 14,4');
    const content = text(fixture);
    expect(content).toContain('Stand 30.10.2026');
    expect(content).toContain('ROIC 12,3 %');
    expect(content).toContain('140,0 Mrd');
    expect(content).toContain('381,50 EUR');
  });

  it('shows the percentile per factor, missing data and factors the profile does not use', async () => {
    const fixture = await loaded();
    const figure = (field: string) => query(fixture, `[data-figure="${field}"]`)[0];
    expect(plain(figure('pb_ratio'))).toContain('besser als 37 %');
    expect(figure('pb_ratio').querySelector('[data-bar]')).not.toBeNull();
    expect(plain(figure('ev_ebit'))).toContain('keine Daten');
    expect(plain(figure('net_debt_ebitda'))).toContain('nicht aktiv');
    // Reine Information hat kein Perzentil
    expect(plain(figure('pe_ratio'))).not.toContain('besser als');
  });

  it('shows the balance sheet quality, not active in profile v1 (F2.1)', async () => {
    const fixture = await loaded();
    const figure = (field: string) => plain(query(fixture, `[data-figure="${field}"]`)[0]);
    expect(figure('f_score')).toContain('F-Score 7');
    expect(figure('operating_accruals')).toContain('Accruals -2,8 %');
    expect(figure('cfo_assets')).toContain('CFO/Bilanzsumme 12,7 %');
    // Das Profil des jüngsten Laufs nutzt sie nicht
    expect(figure('f_score')).toContain('nicht aktiv');
  });

  it('shows the net share issuance, not active in profile v1 (F2.2)', async () => {
    const fixture = await loaded();
    const figure = plain(query(fixture, '[data-figure="net_share_issuance"]')[0]);
    expect(figure).toContain('Netto-Emission -2,1 %');
    expect(figure).toContain('nicht aktiv');
  });

  it('shows the momentum as information, not as a factor (F2.3)', async () => {
    const fixture = await loaded();
    const figure = plain(query(fixture, '[data-figure="momentum_12_1"]')[0]);
    expect(figure).toContain('Momentum 12-1');
    expect(figure).toContain('12,3 %');
    expect(figure).not.toContain('besser als');
  });

  describe('fundamental anchors (F3.2a)', () => {
    const anchors = {
      scoring_run_id: 2,
      epv_per_share: 100.4,
      price_to_epv: 3.8,
      implied_fcf_growth: 0.081,
      price_to_epv_r_low: 3.3,
      price_to_epv_r_high: 4.3,
      implied_fcf_growth_r_low: 0.056,
      implied_fcf_growth_r_high: 0.104,
    };
    const section = (fixture: Fixture) => plain(query(fixture, '[data-section="anchors"]')[0]);

    it('shows earnings power, price ratio and implied growth with the sensitivity', async () => {
      const fixture = await loaded({
        ...INSTRUMENT,
        industry: 'Software - Application',
        anchors,
      });
      const content = section(fixture);
      expect(content).toContain('100,40 EUR');
      expect(content).toContain('381,50 EUR');
      expect(content).toContain('3,80');
      expect(content).toContain('8,1 %');
      // Spalten der Sensitivität: Kapitalkosten des Laufs und je ein Punkt darunter und darüber
      expect(content).toContain('7 %');
      expect(content).toContain('9 %');
      expect(content).toContain('10,4 %');
      expect(content).toContain('10 Jahre');
      // F20 der UI-Sichtung: jeder Kopf der Sensitivität erklärt sich
      expect(controlsWithoutTooltip(fixture)).toEqual([]);
      const heads = query(fixture, 'table.sensitivity thead th');
      expect(heads).toHaveLength(4);
      expect(heads[0].querySelector('app-term')).not.toBeNull();
    });

    it('names financials as the reason for missing anchors', async () => {
      const fixture = await loaded();
      expect(section(fixture)).toContain('Finanzwert');
    });

    it('names missing data otherwise', async () => {
      const fixture = await loaded({ ...INSTRUMENT, industry: 'Airlines' });
      expect(section(fixture)).toContain('fehlen');
      expect(section(fixture)).not.toContain('Finanzwert');
    });
  });

  it('warns when the fetch was incomplete and shows its notes', async () => {
    const fixture = await loaded({
      ...INSTRUMENT,
      latest: { ...INSTRUMENT.latest!, fetch_ok: false, errors: ['Bilanz fehlt'] },
    });
    const content = text(fixture);
    expect(content).toContain('Abruf unvollständig');
    expect(content).toContain('Hinweise vom Abruf: Bilanz fehlt');
  });

  it('draws the composite as sparkline and lists the history, newest first', async () => {
    const fixture = await loaded();
    const spark = query(fixture, 'app-sparkline svg')[0];
    expect(spark.getAttribute('aria-label')).toContain('Verlauf des Composite');
    const rows = query(fixture, 'tr[data-scoring-run]');
    expect(rows.map((r) => r.getAttribute('data-scoring-run'))).toEqual(['2', '1']);
    expect(rows[1].textContent).toContain('0,71');
    const link = rows[1].querySelector('a');
    expect(link?.getAttribute('href')).toBe('/ranking/1');
    expect(tooltip(fixture, link ?? undefined)).toContain('Ranking dieses Bewertungslaufs');
  });

  it('marks a value trap in the header', async () => {
    const [older, newest] = INSTRUMENT.score_history;
    const fixture = await loaded({
      ...INSTRUMENT,
      score_history: [older, { ...newest, value_trap_flag: true }],
    });
    expect(query(fixture, 'app-page-header app-value-trap-badge .badge')).toHaveLength(1);
  });

  it('shows the value line, for a financial from the book value (F3.2b)', async () => {
    const fixture = await loaded();
    const section = query(fixture, '[data-section="value-history"]')[0];
    // Allianz ist Versicherer: Branche unter den Präfixen der Branchenregel
    expect(plain(section?.querySelector('.legend') ?? undefined)).toBe('Kurs Wert aus Buchwert');
    expect(plain(section?.querySelector('[data-gap]') ?? undefined)).toContain('Wert aus Buchwert');
  });

  it('waits for the weekly run without an annual statement', async () => {
    const fixture = await loaded(INSTRUMENT, { points: [], lines: [], closes: [] });
    const section = query(fixture, '[data-section="value-history"]')[0];
    expect(plain(section)).toContain('Noch keine Wertlinie');
  });

  it('says when market-data cannot answer for the value line', async () => {
    const fixture = await loaded(INSTRUMENT, { detail: 'market-data nicht erreichbar' }, 503);
    const section = query(fixture, '[data-section="value-history"]')[0];
    expect(section.querySelector('[role="alert"]')).not.toBeNull();
    expect(plain(section)).toBe(
      'Die Wertlinie ist gerade nicht verfügbar: Der Dienst market-data antwortet nicht.',
    );
    // Der Rest der Seite bleibt
    expect(plain(query(fixture, '[data-card="rank"]')[0])).toContain('1 von 84');
  });

  it('leads back to the ranking with its filters (F23)', async () => {
    const fixture = render('ALV.DE');
    TestBed.inject(RankingLink).remember({
      path: '/ranking/7',
      queryParams: { index: 'DAX', q: 'alli' },
    });
    await respond(fixture, URL, INSTRUMENT);
    const link = query<HTMLAnchorElement>(fixture, 'app-back-link a')[0];
    expect(link.getAttribute('href')).toBe('/ranking/7?index=DAX&q=alli');
    expect(link.textContent?.trim()).toBe('← Ranking');
  });

  it('leads back to the latest ranking without a visit', async () => {
    const link = query<HTMLAnchorElement>(await loaded(), 'app-back-link a')[0];
    expect(link.getAttribute('href')).toBe('/ranking');
  });

  it('says when the title does not exist', async () => {
    const fixture = render('GIBTS.DE');
    await respond(fixture, '/api/v1/instruments/GIBTS.DE', { detail: 'Titel nicht gefunden' }, 404);
    expect(query(fixture, '[role="alert"]')[0]?.textContent).toContain('Titel nicht gefunden');
  });

  it('explains every control, label and abbreviation (tests 1 and 2)', async () => {
    const fixture = await loaded();
    expect(controlsWithoutTooltip(fixture)).toEqual([]);
    expect(abbreviationsWithoutExplanation(fixture)).toEqual([]);
    // Spaltenköpfe mit scope (Spec, Barrierefreiheit)
    expect(headersWithoutScope(fixture)).toEqual([]);
  });
});
