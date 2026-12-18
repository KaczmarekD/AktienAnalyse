import type { RunSummary } from '../api/types.gen';
import { MISSING } from '../shared/format';

type Counts = Pick<RunSummary, 'scored_count' | 'universe_size' | 'failed_count'>;

/**
 * Titel, die abgerufen wurden, aber keinen Composite haben (F03, UI-Sichtung 12/2026): Universum
 * ohne die gescheiterten Abrufe und ohne die bewerteten, also auch die unter der Größenschwelle.
 */
export function unscoredCount(run: Counts): number {
  if (run.universe_size === null || run.scored_count === null) {
    return 0;
  }
  return Math.max(0, run.universe_size - (run.failed_count ?? 0) - run.scored_count);
}

/**
 * Zähler eines Laufs als Satz, z. B. „88 von 90 bewertet, 2 ohne Composite“ (verb „bewertet“)
 * oder „87 von 90, 2 ohne Composite, 1 fehlgeschlagen“. Fehlgeschlagen heißt: Der Abruf
 * scheiterte. Ohne Zähler „–“.
 */
export function scoredText(run: Counts, verb?: string): string {
  if (run.scored_count === null) {
    return MISSING;
  }
  const total = run.universe_size === null ? '' : ` von ${run.universe_size}`;
  const parts = [`${run.scored_count}${total}${verb ? ` ${verb}` : ''}`];
  const unscored = unscoredCount(run);
  if (unscored) {
    parts.push(`${unscored} ohne Composite`);
  }
  if (run.failed_count) {
    parts.push(`${run.failed_count} fehlgeschlagen`);
  }
  return parts.join(', ');
}

/** Erste Zeile einer Fehlermeldung, für den Hinweis über den technischen Details. */
export function firstLine(error: string | null): string | undefined {
  const line = error?.split('\n').find((part) => part.trim() !== '');
  return line?.trim();
}
