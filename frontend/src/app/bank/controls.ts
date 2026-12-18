import type { BankAccount, BankConnection, BankImport, BankSync } from '../api/types.gen';

/** Steht bei jeder Bankverbindung und im Abruf (bankanbindung.md, Oberfläche). */
export const READ_ONLY = 'Nur lesender Zugriff. Dieses System kann keine Aufträge erteilen.';

/** Tooltips der Seite „Banken“ (Bankverbindungen) und ihrer Dialoge (D9.4a). */
export const BANK_CONTROLS = {
  create:
    'Eine Bank verbinden: Bank, Anmeldename und ein Name für die Verbindung. Die PIN kommt erst beim Abruf.',
  // F08 der UI-Sichtung: Gründe am gesperrten „Neue Verbindung“
  createLoading: 'Lädt die angebotenen Banken …',
  createUnavailable:
    'Die angebotenen Banken sind gerade nicht erreichbar. Neu laden, wenn der Server wieder antwortet.',
  noBank:
    'Gerade ist keine Bank angeboten. Der Server braucht dafür eine Produktnummer und einen Schlüssel (Betrieb).',
  empty: 'Noch keine Bankverbindung. Lege mit „Neue Verbindung“ die erste an.',
  emptyNoBank: 'Noch keine Bankverbindung.',
  rename: 'Den Namen der Verbindung ändern. Bank und Anmeldename bleiben.',
  end: 'Die Verbindung endet und bleibt im Verlauf. Ein beendeter Zugang ruft nichts mehr ab.',
  endConfirm: 'Bankverbindung beenden',
  endCancel: 'Die Verbindung bleibt, wie sie ist.',
  sync: 'Den Bestand jetzt bei der Bank abrufen, mit PIN und Freigabe in der App der Bank.',
  save: 'Die Verbindung speichern.',
  saveBlocked: 'Erst einen Namen eingeben, beim Anlegen auch die Bank und den Anmeldenamen.',
  cancel: 'Schließen, ohne zu speichern.',
  start: 'Mit dieser PIN anmelden und abrufen. Die PIN wird nicht gespeichert.',
  startBlocked: 'Erst die PIN eingeben.',
  startInsecure:
    'Die PIN geht nur über eine sichere Verbindung (HTTPS). Bitte die Seite über HTTPS öffnen.',
  confirm: 'Sagen, dass der Abruf in der App der Bank freigegeben ist.',
  sendTan: 'Die TAN an die Bank schicken. Sie wird nicht gespeichert.',
  tanBlocked: 'Erst die TAN eingeben.',
  tanSent: 'Die TAN ist gesendet. Die Bank prüft sie.',
  abort: 'Den Abruf abbrechen. Bei der Bank ändert sich nichts.',
  close: 'Den Dialog schließen.',
  closeWaiting:
    'Wartet, bis das Depot den Abruf übernommen hat. Das dauert höchstens einige Sekunden.',
  closeIdle: 'Schließen, ohne abzurufen.',
  closeStale:
    'Den Dialog schließen, solange der Server nicht antwortet. Ohne Freigabe endet der Abruf von selbst.',
  // D9.4b: Verknüpfen mit einem Depot
  link: 'Dieses Depotkonto mit einem deiner Depots verknüpfen. Jeder Abruf ergibt dann dort einen neuen Depotstand.',
  changeLink:
    'Die Kasse der Verknüpfung ändern. Das Depot bleibt; ein anderes erst nach dem Lösen.',
  unlink: 'Die Verknüpfung lösen. Das Depot und seine Depotstände bleiben.',
  unlinkConfirm: 'Verknüpfung lösen',
  unlinkCancel: 'Die Verknüpfung bleibt, wie sie ist.',
  saveLink: 'Die Verknüpfung speichern.',
  saveLinkBlocked: 'Kein freies Depot zur Wahl. Erst unter „Meine Depots“ eines anlegen.',
  cashNone: 'Die Verbindung kennt noch kein Verrechnungskonto. Es erscheint mit einem Abruf.',
  cashTaken: 'Jedes Verrechnungskonto ist schon die Kasse eines anderen Depots.',
  cash: 'An: Der Saldo des Verrechnungskontos ersetzt bei jedem Abruf die Kasse des Depots. Aus: Die Kasse bleibt, wie sie im Depot steht.',
} as const;

export const CONNECTION_STATUS: Record<BankConnection['status'], string> = {
  active: 'aktiv',
  ended: 'beendet',
};

export const CONNECTION_STATUS_TIP: Record<BankConnection['status'], string> = {
  active: 'Die Verbindung kann abrufen.',
  ended:
    'Die Verbindung ruft nichts mehr ab. Eine beendete Verbindung lässt sich nicht wieder aufnehmen.',
};

/** Art eines Kontos der Bank (D9.3c): Depot oder Verrechnungskonto. */
export const ACCOUNT_KIND: Record<BankAccount['kind'], { label: string; tip: string }> = {
  depot: {
    label: 'Depotkonto',
    tip: 'Ein Wertpapierdepot bei der Bank. Mit einem Depot verknüpft, kommt sein Bestand mit jedem Abruf.',
  },
  cash: {
    label: 'Verrechnungskonto',
    tip: 'Ein Girokonto der Bank. Sein Saldo kann die Kasse eines verknüpften Depots sein, standardmäßig aus.',
  },
};

/** Überschrift je Stand eines Abrufs (BANK-07). */
export const SYNC_STATE: Record<BankSync['state'], string> = {
  started: 'Verbinde mit der Bank und rufe ab …',
  challenge: 'Freigabe nötig',
  done: 'Abgerufen',
  failed: 'Abruf gescheitert',
  cancelled: 'Abgebrochen',
};

type FailReason = NonNullable<BankSync['reason']>;

/** Grund eines gescheiterten Abrufs, falls die Bank keinen Text nennt. */
export const SYNC_REASON: Record<FailReason, string> = {
  auth: 'Die Bank hat die Anmeldung abgelehnt. Bitte Anmeldename und PIN prüfen.',
  sca_timeout: 'Die Freigabe kam nicht rechtzeitig. Bitte den Abruf neu starten.',
  unsupported: 'Die Bank bietet diesen Abruf nicht an.',
  bank_error: 'Die Bank hat einen Fehler gemeldet. Bitte später noch einmal versuchen.',
  parse_error: 'Die Antwort der Bank war nicht lesbar. Es wurde nichts übernommen.',
};

/**
 * D9.6: Was aus einem Abruf im Depot wurde (``GET /depots/{id}/bank-imports``), als Überschrift
 * und als Erklärung.
 */
export const IMPORT_OUTCOME: Record<BankImport['outcome'], { label: string; text: string }> = {
  saved: {
    label: 'Übernommen',
    text: 'Der Bestand der Bank ist ein neuer Depotstand.',
  },
  rejected: {
    label: 'Nicht übernommen',
    text: 'Das Depot übernimmt einen Bestand nur, wenn es jede Zeile erkennt. Die bisherigen Depotstände bleiben.',
  },
  failed: {
    label: 'Nicht übernommen',
    text: 'Die bisherigen Depotstände bleiben.',
  },
  outdated: {
    label: 'Nicht übernommen',
    text: 'Ein neuerer Abruf war schon übernommen; dieser ändert nichts.',
  },
};

/** D9.6: Tooltips der Liste nicht erkannter Zeilen. */
export const IMPORT_CONTROLS = {
  showRows: 'Die Zeilen mit ihrem Grund zeigen.',
  hideRows: 'Die Zeilen wieder einklappen.',
} as const;

/** D9.6: Texte der Liste nicht erkannter Zeilen und der Anmerkungen. */
export const IMPORT_TEXT = {
  toggle: (total: number) => `Zeilen (${total})`,
  line: (line: number) => `Zeile ${line}:`,
  more: (count: number) => `… und ${count} weitere.`,
  remarks: 'Anmerkungen zum Abgleich:',
} as const;

/** „1 Zeile“, „3 Zeilen“. */
export function rows(count: number): string {
  return count === 1 ? '1 Zeile' : `${count} Zeilen`;
}

/** D9.6: Wie viele nicht erkannte Zeilen die Antwort nicht mehr nennt (``rejected_total``). */
export function moreRows(item: BankImport): number {
  return Math.max(0, item.rejected_total - item.rejected.length);
}

/** D9.6: ob es zum Abruf etwas zu sagen gibt: nicht übernommen oder mit Anmerkungen. */
export function importShown(item: BankImport): boolean {
  return item.outcome !== 'saved' || item.warnings.length > 0;
}

/** BANK-07: Ohne Freigabe endet ein Abruf nach fünf Minuten (``SCA_TIMEOUT`` in depot-gateway). */
export const APPROVAL_MS = 5 * 60_000;

/**
 * Was von der Frist bleibt, als „m:ss“: die der Bank, höchstens fünf Minuten ab dem Zeitpunkt,
 * an dem der Dialog die Freigabe zuerst sah.
 */
export function remaining(deadline: string | null, seen: number, now: number): string {
  const bank = deadline === null ? Number.POSITIVE_INFINITY : new Date(deadline).getTime();
  const end = Math.min(bank, seen + APPROVAL_MS);
  const seconds = Math.max(0, Math.ceil((end - now) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

/** Antworten mit Grund in ``detail``. */
const REASONED = new Set([403, 404, 409, 422]);

/** Warum ein Abruf nicht startete oder eine Antwort nicht ankam, als Satz. */
export function startError(status: number | undefined, detail: string | undefined): string {
  if (status !== undefined && REASONED.has(status) && detail) {
    return sentence(detail);
  }
  switch (status) {
    case 429:
      return 'Höchstens drei Abrufe je Verbindung und Stunde. Bitte später noch einmal.';
    case 502:
      return 'Die Bankanbindung kann den Abruf gerade nicht führen. Bitte später noch einmal.';
    case 503:
      return 'Die Bankanbindung ist gerade nicht erreichbar.';
    default:
      return 'Das hat nicht geklappt. Ist der Server erreichbar?';
  }
}

/** Warum das Verknüpfen oder Lösen nicht geklappt hat, nach ``failed`` (D9.4b). */
export function linkError(
  status: number | undefined,
  detail: string | undefined,
  failed = 'Speichern hat nicht geklappt.',
): string {
  return `${failed} ${linkReason(status, detail)}`;
}

function linkReason(status: number | undefined, detail: string | undefined): string {
  if ((status === 404 || status === 409 || status === 422) && detail) {
    return sentence(detail);
  }
  switch (status) {
    case 502:
      return 'Die Bankanbindung konnte das Konto nicht prüfen. Bitte später noch einmal.';
    case 503:
      return 'Depots oder Bankanbindung sind gerade nicht erreichbar.';
    default:
      return 'Ist der Server erreichbar?';
  }
}

/** Ein Text als Satz mit Punkt. */
export function sentence(text: string): string {
  return /[.!?]$/.test(text) ? text : `${text}.`;
}
