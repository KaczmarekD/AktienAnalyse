// Texte der Profil-Seiten, die nicht ins Start-Bundle gehören (Styleguide: Texte in controls.ts).

/**
 * F34 der UI-Sichtung: Kommentare, die frühere Stände des Servers zu „Standard“ v1 und v2
 * gespeichert haben, mit Namen von Variablen und Verweisen auf ADRs. Die Datenbank ändert sie
 * nie; das UI zeigt sie verständlich. Neue Installationen speichern gleich diese Texte.
 */
const STORED_COMMENTS: Readonly<Record<string, string>> = {
  'Startwerte aus ENV (VALUE_WEIGHT, QUALITY_WEIGHT, MIN_MARKET_CAP)':
    'Startwerte aus der Konfiguration (Gewichtung und Größenschwelle)',
  'ADR-0011 (F2.5): Faktoren mit belegter Praemie, Branchenregel und Value-Trap-Regel mit Momentum an':
    'Neue Methodik: Faktoren mit belegter Prämie, Branchenregel für Finanzwerte und Value-Trap-Regel mit Momentum',
};

/** Der Kommentar einer Version, wie das UI ihn zeigt. */
export function versionComment(comment: string): string {
  return STORED_COMMENTS[comment] ?? comment;
}
