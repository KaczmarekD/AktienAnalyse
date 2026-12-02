import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, effect, input, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatTooltipModule } from '@angular/material/tooltip';

import { depotNewsResource } from '../api/@angular/common.gen';
import { markNewsRead } from '../api/sdk.gen';
import type { DepotNewsData, NewsItem } from '../api/types.gen';
import { DayTimePipe } from '../shared/format';
import { loaded, loadError } from '../shared/resource';
import { FORM_FIELD_DEFAULTS } from '../shared/ui/form-field';
import { AppIcon } from '../shared/ui/icon';
import { AppSection } from '../shared/ui/section';
import { AppState } from '../shared/ui/state';
import { NEWS, NEWS_KIND, NEWS_PERIODS, NewsKind, NewsPeriod } from './controls';

/** Höchstens so viele Meldungen je Abfrage, wie das web-api erlaubt (``MAX_NEWS``). */
const LIMIT = 100;
const DAY_MS = 24 * 60 * 60 * 1000;
/** „Weitere News suchen“ (NEWS-08): die Suche öffnet der Browser, das System ruft sie nie ab. */
const GOOGLE_NEWS = 'https://news.google.com/search';

/**
 * News eines Depots (D6.5, NEWS-07, NEWS-08, NEWS-13): Meldungen zu den Positionen des neuesten
 * Depotstands, neueste zuerst, Hauptthemen vorn, Erwähnungen eingeklappt. Filter nach Art,
 * Wertpapier und Zeitraum (beim Server) und Quelle (in der Liste). „neu“ heißt: nach dem
 * letzten Besuch eingegangen; nach dem ersten Laden setzt die Ansicht die Marke auf jetzt.
 * Namensabgleiche sind gekennzeichnet. Kein Volltext: Schlagzeile, Quelle, Zeitpunkt, Link und
 * ein kurzer Auszug.
 */
@Component({
  selector: 'app-news-panel',
  imports: [
    AppIcon,
    AppSection,
    AppState,
    DayTimePipe,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatTooltipModule,
    NgTemplateOutlet,
  ],
  // Felder mit Rand wie in der Designvorlage; ohne sind die Beschriftungen zu kontrastarm (axe)
  providers: [FORM_FIELD_DEFAULTS],
  templateUrl: './news-panel.html',
  styleUrl: './news-panel.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class NewsPanel {
  readonly depotId = input.required<number>();
  /** Depotstand: ändert er sich, lädt die Liste neu. */
  readonly version = input(0);
  /** Die ISINs der Positionen, für den Filter nach Wertpapier. */
  readonly isins = input<readonly string[]>([]);
  /** Namen der Wertpapiere im Depot je ISIN; ohne Namen steht die ISIN da. */
  readonly names = input<Record<string, string>>({});

  protected readonly tips = NEWS;
  protected readonly kindOptions = Object.entries(NEWS_KIND).map(([value, kind]) => ({
    value,
    label: kind.label,
  }));
  protected readonly periods = NEWS_PERIODS;

  protected readonly kind = signal<NewsKind | ''>('');
  protected readonly period = signal<NewsPeriod>('');
  protected readonly security = signal('');
  protected readonly source = signal('');
  protected readonly showMentions = signal(false);

  private readonly resource = depotNewsResource(() => {
    this.version();
    const query: NonNullable<DepotNewsData['query']> = { limit: LIMIT };
    const kind = this.kind();
    if (kind) {
      query.kind = [kind];
    }
    const days = Number(this.period());
    if (days) {
      query.since = new Date(Date.now() - days * DAY_MS).toISOString();
    }
    if (this.security()) {
      query.isin = this.security();
    }
    return { path: { depot_id: this.depotId() }, query };
  });

  protected readonly result = computed(() => loaded(this.resource));
  protected readonly error = computed(() => loadError(this.resource, 'Depot nicht gefunden.'));
  /** Quellen der geladenen Meldungen, für den Filter. */
  protected readonly sources = computed(() =>
    [...new Set((this.result()?.items ?? []).map((item) => item.source))].sort((a, b) =>
      a.localeCompare(b, 'de'),
    ),
  );
  private readonly items = computed(() =>
    (this.result()?.items ?? []).filter((item) => !this.source() || item.source === this.source()),
  );
  protected readonly main = computed(() => this.items().filter((item) => isMain(item)));
  protected readonly mentions = computed(() => this.items().filter((item) => !isMain(item)));
  protected readonly fresh = computed(() => this.items().filter((item) => item.new).length);
  /** Die Wertpapiere des Depots für den Filter, nach Namen (ohne Namen die ISIN). */
  protected readonly securities = computed(() =>
    this.isins()
      .map((isin): [string, string] => [isin, this.names()[isin] ?? isin])
      .sort(([, a], [, b]) => a.localeCompare(b, 'de')),
  );
  /** NEWS-08: die Google-News-Suche zum gewählten Wertpapier. */
  protected readonly searchUrl = computed(() => {
    const isin = this.security();
    if (!isin) {
      return undefined;
    }
    const term = this.names()[isin] ?? isin;
    return `${GOOGLE_NEWS}?q=${encodeURIComponent(term)}&hl=de&gl=DE&ceid=DE:de`;
  });

  /** Depot, dessen Marke diese Ansicht schon gesetzt hat. */
  private markedFor: number | undefined;

  constructor() {
    // „neu seit dem letzten Besuch“: nach dem ersten Laden gilt als gesehen, was geladen ist,
    // bis zur jüngsten Meldung (nicht „jetzt“: was danach eingeht, bleibt neu). Die Liste zeigt
    // bis zum nächsten Besuch, was vorher neu war.
    effect(() => {
      const depotId = this.depotId();
      const result = this.result();
      if (!result || this.markedFor === depotId) {
        return;
      }
      this.markedFor = depotId;
      const newest = newestReceived(result.items);
      if (newest !== undefined) {
        void markNewsRead({ path: { depot_id: depotId }, body: { read_until: newest } });
      }
    });
  }

  protected kindOf(item: NewsItem): { label: string; tip: string } {
    return NEWS_KIND[item.kind];
  }

  /** Die Wertpapiere einer Meldung im Depot, Hauptthemen zuerst. */
  protected securitiesOf(item: NewsItem): string {
    return item.links.map((link) => this.names()[link.isin] ?? link.isin).join(', ');
  }

  /** NEWS-05: per Namensabgleich zugeordnet, im UI gekennzeichnet. */
  protected byName(item: NewsItem): boolean {
    return item.links.some((link) => link.matched_by === 'name');
  }

  protected select(target: 'kind' | 'period' | 'security' | 'source', event: Event): void {
    const value = (event.target as HTMLSelectElement).value;
    switch (target) {
      case 'kind':
        this.kind.set(value as NewsKind | '');
        break;
      case 'period':
        this.period.set(value as NewsPeriod);
        break;
      case 'security':
        this.security.set(value);
        break;
      case 'source':
        this.source.set(value);
        break;
    }
  }
}

/** Der jüngste Eingang unter den Meldungen, wie der Server ihn schreibt; ohne Meldungen keiner. */
function newestReceived(items: readonly NewsItem[]): string | undefined {
  let newest: string | undefined;
  for (const item of items) {
    if (newest === undefined || Date.parse(item.received_at) > Date.parse(newest)) {
      newest = item.received_at;
    }
  }
  return newest;
}

/** NEWS-13: Hauptthema, wenn die Meldung eine der Positionen als Hauptthema hat. */
function isMain(item: NewsItem): boolean {
  return item.links.some((link) => link.relevance === 'main');
}
