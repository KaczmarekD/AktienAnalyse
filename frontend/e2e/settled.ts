import type { Page } from '@playwright/test';

/**
 * Wartet, bis keine endliche Animation und kein Übergang mehr läuft. Nach dem Wechsel des
 * Farbschemas gleiten Farben noch (etwa die Beschriftung eines Felds von Angular Material); mitten
 * darin meldet axe zu wenig Kontrast. Endlose Animationen (Ladeanzeigen) zählen nicht.
 */
export async function settled(page: Page): Promise<void> {
  await page.waitForFunction(() =>
    document
      .getAnimations()
      .every(
        (animation) =>
          animation.playState !== 'running' ||
          animation.effect?.getComputedTiming().endTime === Infinity,
      ),
  );
}
