// News eines Depots (D6.5, NEWS-07, NEWS-08, NEWS-13): Hauptthemen zuerst, Erwähnungen
// eingeklappt, „neu seit dem letzten Besuch“ und danach die Marke, Filter beim Server (Art,
// Wertpapier, Zeitraum) und in der Liste (Quelle), Namensabgleich gekennzeichnet, „Weitere News
// suchen“ nur als Link, Links nur in einem neuen Tab ohne Verweis zurück.
import { HttpTestingController } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MATERIAL_ANIMATIONS } from '@angular/material/core';

import type { DepotNews, NewsItem } from '../api/types.gen';
import { apiTestingProviders, query, respond } from '../testing/api';
import {
  abbreviationsWithoutExplanation,
  controlsWithoutTooltip,
  headersWithoutScope,
} from '../testing/tooltips';
import { NewsPanel } from './news-panel';

const SAP = 'DE0007164600';
const ALV = 'DE0008404005';
const URL = '/api/v1/depots/3/news?limit=100';

function item(id: number, overrides: Partial<NewsItem> = {}): NewsItem {
  return {
    news_id: id,
    title: `Made-up headline number ${id}`,
    url: `https://finance.example.com/news/${id}.html`,
    source: 'Example Wire',
    published_at: '2026-11-28T09:30:00+01:00',
    kind: 'press',
    language: 'en',
    snippet: 'Invented text, only for the test.',
    received_at: '2026-11-28T10:00:00+01:00',
    new: false,
    links: [{ isin: SAP, matched_by: 'source_symbol', relevance: 'main', confidence: 1 }],
    ...overrides,
  };
}

const NEWS: DepotNews = {
  depot_id: 3,
  read_until: '2026-11-27T20:00:00+01:00',
  items: [
    item(4, { new: true, kind: 'adhoc', title: 'SAP Ad-hoc' }),
    item(3, {
      source: 'Other Wire',
      links: [{ isin: ALV, matched_by: 'name', relevance: 'main', confidence: 0.5 }],
    }),
    item(2, {
      links: [{ isin: SAP, matched_by: 'source_symbol', relevance: 'mention', confidence: 1 }],
    }),
  ],
};

type Fixture = ComponentFixture<NewsPanel>;

function http(): HttpTestingController {
  return TestBed.inject(HttpTestingController);
}

async function render(body: object = NEWS, status = 200): Promise<Fixture> {
  TestBed.configureTestingModule({
    providers: [
      ...apiTestingProviders(),
      { provide: MATERIAL_ANIMATIONS, useValue: { animationsDisabled: true } },
    ],
  });
  const fixture = TestBed.createComponent(NewsPanel);
  fixture.componentRef.setInput('depotId', 3);
  fixture.componentRef.setInput('isins', [SAP, ALV]);
  fixture.componentRef.setInput('names', { [SAP]: 'SAP SE', [ALV]: 'Allianz SE' });
  await respond(fixture, URL, body, status);
  return fixture;
}

function cell(fixture: Fixture, selector: string): string {
  return (query(fixture, selector)[0]?.textContent ?? '').replace(/\s+/g, ' ').trim();
}

function ids(fixture: Fixture, list: string): string[] {
  return query(fixture, `[data-${list}] > li`).map((li) => li.getAttribute('data-item') ?? '');
}

async function settle(fixture: Fixture): Promise<void> {
  for (let i = 0; i < 3; i++) {
    await new Promise((resolve) => setTimeout(resolve));
    TestBed.tick();
    fixture.detectChanges();
  }
}

async function choose(fixture: Fixture, filter: string, value: string): Promise<void> {
  const select = query<HTMLSelectElement>(fixture, `[data-filter="${filter}"]`)[0];
  select.value = value;
  select.dispatchEvent(new Event('change'));
  await settle(fixture);
}

describe('NewsPanel', () => {
  it('lists main topics first and keeps the mentions folded', async () => {
    const fixture = await render();
    expect(ids(fixture, 'main')).toEqual(['4', '3']);
    expect(query(fixture, '[data-mentions]')).toEqual([]);
    query<HTMLButtonElement>(fixture, '[data-action="toggle-mentions"]')[0].click();
    TestBed.tick();
    expect(ids(fixture, 'mentions')).toEqual(['2']);
  });

  it('names kind, source, time, securities and marks what is new', async () => {
    const fixture = await render();
    const first = '[data-item="4"]';
    expect(cell(fixture, `${first} [data-new]`)).toBe('neu');
    expect(cell(fixture, `${first} [data-kind]`)).toBe('Ad-hoc');
    expect(cell(fixture, `${first} [data-source]`)).toBe('Example Wire');
    expect(cell(fixture, `${first} [data-published]`)).toContain('28.11.2026');
    expect(cell(fixture, `${first} [data-securities]`)).toBe('SAP SE');
    expect(cell(fixture, '[data-fresh]')).toBe('1 neu seit dem letzten Besuch');
    expect(query(fixture, `${first} [data-name-match]`)).toEqual([]);
    expect(cell(fixture, '[data-item="3"] [data-name-match]')).toBe('Namensabgleich');
  });

  it('opens links in a new tab without a way back to this page', async () => {
    const fixture = await render();
    const link = query<HTMLAnchorElement>(fixture, '[data-item="4"] [data-title]')[0];
    expect(link.href).toBe('https://finance.example.com/news/4.html');
    expect(link.target).toBe('_blank');
    expect(link.rel).toBe('noopener noreferrer nofollow');
    expect(link.lang).toBe('en');
  });

  it('sets the marker after the first load', async () => {
    const fixture = await render();
    await settle(fixture);
    const mark = http().expectOne(
      (r) => r.url === '/api/v1/depots/3/news/read' && r.method === 'POST',
    );
    // bis zur jüngsten geladenen Meldung, nicht „jetzt“
    expect(mark.request.body).toEqual({ read_until: '2026-11-28T10:00:00+01:00' });
    mark.flush({ read_until: '2026-11-28T11:00:00+01:00' });
    // ein neues Laden (Filter) setzt die Marke nicht noch einmal
    await choose(fixture, 'kind', 'adhoc');
    await respond(fixture, '/api/v1/depots/3/news?limit=100&kind=adhoc', NEWS);
    http().expectNone((r) => r.url === '/api/v1/depots/3/news/read');
  });

  it('filters kind, security and period at the server, source in the list', async () => {
    const fixture = await render();
    await choose(fixture, 'security', ALV);
    await respond(fixture, `/api/v1/depots/3/news?limit=100&isin=${ALV}`, {
      ...NEWS,
      items: [NEWS.items[1]],
    });
    expect(ids(fixture, 'main')).toEqual(['3']);
    await choose(fixture, 'security', '');
    await respond(fixture, URL, NEWS);
    await choose(fixture, 'source', 'Other Wire');
    expect(ids(fixture, 'main')).toEqual(['3']);
    await choose(fixture, 'period', '7');
    const request = http().expectOne((r) => r.urlWithParams.includes('since='));
    const since = new URLSearchParams(request.request.urlWithParams.split('?')[1]).get('since');
    expect(since).toMatch(/^\d{4}-\d{2}-\d{2}T/);
  });

  it('offers a Google News search for the chosen security, only as a link', async () => {
    const fixture = await render();
    expect(query(fixture, '[data-search]')).toEqual([]);
    await choose(fixture, 'security', SAP);
    const link = query<HTMLAnchorElement>(fixture, '[data-search]')[0];
    expect(link.href).toBe('https://news.google.com/search?q=SAP%20SE&hl=de&gl=DE&ceid=DE:de');
    expect(link.rel).toBe('noopener noreferrer');
  });

  it('says so when there are no news and sets no marker', async () => {
    const fixture = await render({ ...NEWS, items: [] });
    expect(cell(fixture, 'app-state')).toContain('Keine News zu den Positionen');
    await settle(fixture);
    http().expectNone((r) => r.url === '/api/v1/depots/3/news/read');
  });

  it('names the error when the server is unavailable', async () => {
    const fixture = await render({ detail: 'News nicht verfuegbar' }, 503);
    expect(cell(fixture, 'app-state')).not.toBe('');
  });

  it('has a tooltip on every control, badge and label', async () => {
    const fixture = await render();
    query<HTMLButtonElement>(fixture, '[data-action="toggle-mentions"]')[0].click();
    TestBed.tick();
    expect(controlsWithoutTooltip(fixture)).toEqual([]);
    expect(abbreviationsWithoutExplanation(fixture)).toEqual([]);
    expect(headersWithoutScope(fixture)).toEqual([]);
  });
});
