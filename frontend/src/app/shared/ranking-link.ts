import { Injectable, signal } from '@angular/core';
import type { Params } from '@angular/router';

/** Ein Ranking mit Filtern, als Ziel eines Links. */
export interface RankingTarget {
  path: string;
  queryParams: Params;
}

/**
 * Wohin „← Ranking“ im Titel-Detail führt (F23, UI-Sichtung 12/2026): das zuletzt gezeigte
 * Ranking mit Index-Filter und Suche, wie es in der Adresse stand. Ohne Besuch das jüngste.
 */
@Injectable({ providedIn: 'root' })
export class RankingLink {
  private readonly last = signal<RankingTarget>({ path: '/ranking', queryParams: {} });
  readonly target = this.last.asReadonly();

  remember(target: RankingTarget): void {
    this.last.set(target);
  }
}
