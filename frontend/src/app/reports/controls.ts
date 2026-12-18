import type { ReportScheduleV1, ReportSubscription } from '../api/types.gen';

/** Tooltips der Seite „Berichte“ (D7.6b): jedes Bedienelement sagt, was es tut. */
export const REPORT_CONTROLS = {
  create:
    'Ein neues Abo: welche Depots, wann und welche Bausteine. Die Mail geht an deine Adresse.',
  edit: 'Termin, Depots und Bausteine ändern. Der Status bleibt.',
  preview: 'Den Bericht bis jetzt ansehen, wie die Mail. Es wird nichts verschickt.',
  sendNow: 'Den Bericht jetzt an deine Adresse schicken. Höchstens einmal je Minute.',
  pause: 'Bis zum Fortsetzen kommt kein Bericht.',
  resume: 'Die Berichte kommen wieder zu den Terminen.',
  end: 'Das Abo endet und bleibt im Verlauf. Es lässt sich nicht wieder aufnehmen.',
  endConfirm: 'Abo beenden',
  endCancel: 'Das Abo bleibt, wie es ist.',
  close: 'Die Ansicht schließen.',
  openDigest: 'Den Bericht ansehen, wie die Mail.',
  refreshArchive: 'Das Archiv neu laden, etwa nach „Jetzt senden“.',
  account: 'Die Mail-Adresse im Konto eintragen und bestätigen.',
  save: 'Das Abo speichern.',
  cancel: 'Schließen, ohne zu speichern.',
  allDepots: 'Alle eigenen Depots und Beobachtungslisten, auch neue.',
  alerts:
    'Zusätzlich eine Mail bei einem neuen kritischen Hinweis oder einer neuen Ad-hoc-Mitteilung, höchstens eine am Tag.',
  // Befunde der UI-Sichtung 12/2026: Gründe gesperrter Buttons (F17, F30) und Felder (F04, F15)
  noEmail: 'Für Berichte braucht dein Konto eine bestätigte Mail-Adresse. Trage sie im Konto ein.',
  pausedSend: 'Das Abo ist pausiert und verschickt nichts. Erst fortsetzen.',
  busy: 'Am Abo läuft gerade eine Aktion.',
  saving: 'Das Abo wird gerade gespeichert.',
  noModule: 'Wähle mindestens einen Baustein.',
  noTime: 'Trage eine Uhrzeit ein.',
  kind: 'Wie oft der Bericht kommt. „Täglich“ heißt Montag bis Freitag, die anderen zählen alle Tage.',
  weekday: 'An diesem Tag kommt der Bericht, auch am Wochenende.',
  day: 'Der Tag im Monat (1. bis 28.) oder der letzte Handelstag des Monats (Montag bis Freitag).',
  at: 'Uhrzeit in der Zeitzone des Abos. Die Mail kommt einige Minuten später.',
  everyDays: 'Abstand zwischen zwei Berichten in Tagen, Wochenenden mitgezählt.',
  anchor: 'Der erste Termin; danach alle N Tage.',
  depot: 'Dieses Depot in den Bericht aufnehmen.',
} as const;

export const STATUS: Record<ReportSubscription['status'], string> = {
  active: 'aktiv',
  paused: 'pausiert',
  ended: 'beendet',
};

export const STATUS_TIP: Record<ReportSubscription['status'], string> = {
  active: 'Die Berichte kommen zu den Terminen.',
  paused: 'Bis zum Fortsetzen kommt kein Bericht.',
  ended: 'Es kommt kein Bericht mehr. Ein beendetes Abo lässt sich nicht fortsetzen.',
};

export type ReportModule = ReportSubscription['modules'][number];

/** Bausteine eines Berichts (BER-03) in der Reihenfolge der Mail. */
export const MODULES: Record<ReportModule, { label: string; tip: string }> = {
  overview: {
    label: 'Überblick',
    tip: 'Wert, Einstand und Differenz, dazu der Wert der heutigen Mengen zu Beginn des Zeitraums.',
  },
  hints: {
    label: 'Hinweise',
    tip: 'Neue, weiterhin bestehende (ab Warnung) und erledigte Hinweise.',
  },
  scores: {
    label: 'Scores',
    tip: 'Aktien, deren Perzentil sich um 10 Punkte oder mehr bewegt hat.',
  },
  news: { label: 'News', tip: 'Meldungen seit dem letzten Bericht, Pflichtmitteilungen zuerst.' },
  maturities: { label: 'Fälligkeiten', tip: 'Fälligkeiten und Kupons der Anleihen in 90 Tagen.' },
  market: { label: 'Markt', tip: 'Top und Flop des jüngsten Bewertungslaufs.' },
};

export const KINDS: Record<ReportScheduleV1['kind'], string> = {
  daily: 'täglich (Mo bis Fr)',
  weekly: 'wöchentlich',
  every_n_days: 'alle N Tage',
  monthly: 'monatlich',
  quarterly: 'quartalsweise',
};

export const WEEKDAYS = [
  'Montag',
  'Dienstag',
  'Mittwoch',
  'Donnerstag',
  'Freitag',
  'Samstag',
  'Sonntag',
] as const;

/** Der Termin in einem Satz, etwa „wöchentlich am Montag um 07:00“. */
export function describeSchedule(schedule: ReportScheduleV1): string {
  const at = (schedule.at ?? '07:00:00').slice(0, 5);
  const zone =
    schedule.timezone && schedule.timezone !== 'Europe/Berlin' ? ` (${schedule.timezone})` : '';
  const day = schedule.last_trading_day ? 'am letzten Handelstag' : `am ${schedule.day ?? 1}.`;
  switch (schedule.kind) {
    case 'daily':
      return `täglich Mo bis Fr um ${at}${zone}`;
    case 'weekly':
      return `wöchentlich am ${WEEKDAYS[schedule.weekday ?? 0]} um ${at}${zone}`;
    case 'every_n_days':
      return `alle ${schedule.every_days ?? 1} Tage um ${at}${zone}`;
    case 'monthly':
      return `monatlich ${day} um ${at}${zone}`;
    case 'quarterly':
      return `quartalsweise ${day} um ${at}${zone}`;
  }
}
