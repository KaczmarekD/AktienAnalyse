import { inject, Injectable } from '@angular/core';

import { latestRankingResource } from '../api/@angular/common.gen';
import { LiveStore } from './realtime/live.store';

/**
 * Das jüngste Ranking, einmal für die ganze App (F36, UI-Sichtung 12/2026): Ranking, Titel-Detail
 * und Begriffe teilen eine Anfrage, statt dass jede Ansicht es selbst lädt. Neu geladen wird es,
 * wenn der WebSocket ein neues Ranking meldet (P4.6), und nach einem Fehler, sobald eine Ansicht
 * es wieder braucht (``use``).
 */
@Injectable({ providedIn: 'root' })
export class LatestRanking {
  private readonly live = inject(LiveStore);
  private readonly resource = latestRankingResource(() => {
    this.live.rankingVersion();
    return {};
  });

  /** Für eine Ansicht, die es anzeigt: nach einem Fehler (etwa 401) lädt es neu. */
  use(): typeof this.resource {
    if (this.resource.error()) {
      this.resource.reload();
    }
    return this.resource;
  }
}
