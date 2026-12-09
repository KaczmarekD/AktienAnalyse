// Antworten des web-api für die Tests der Bankverbindungen (D9.4a, D9.4b).
import type {
  BankAccount,
  BankChallenge,
  BankConnection,
  BankSource,
  BankSync,
  DepotBankLink,
  HistoryEntry,
} from '../api/types.gen';

export const DKB: BankSource = {
  id: 'dkb-fints',
  name: 'DKB',
  kind: 'bank',
  auth: 'pin_tan',
  capabilities: ['holdings', 'cost_basis', 'cash'],
};

export const TESTBANK: BankSource = {
  id: 'fake-bank',
  name: 'Testbank (ohne echte Bank)',
  kind: 'bank',
  auth: 'pin_tan',
  capabilities: ['holdings', 'cost_basis'],
};

/** Ein Datei-Adapter: Er gehört zum Import im Depot, nicht zu den Bankverbindungen. */
export const PP_FILE: BankSource = {
  id: 'pp-csv',
  name: 'Portfolio Performance (CSV)',
  kind: 'file',
  auth: 'none',
  capabilities: ['holdings', 'cost_basis'],
};

export const SYNC_ID = '0123456789abcdef0123456789abcdef';

export function connection(
  values: Partial<BankConnection> & Pick<BankConnection, 'id'>,
): BankConnection {
  return {
    label: 'DKB privat',
    login_name: 'anna.muster',
    source: 'dkb-fints',
    status: 'active',
    created_at: '2026-12-01T09:00:00+01:00',
    status_at: '2026-12-01T09:00:00+01:00',
    ...values,
  };
}

export function account(values: Partial<BankAccount> & Pick<BankAccount, 'id'>): BankAccount {
  return {
    kind: 'depot',
    masked: '…7890',
    first_seen_at: '2026-12-02T10:15:00+01:00',
    ...values,
  };
}

/** Die Verknüpfung eines Depots mit dem Depotkonto 11 der Verbindung 3 (D9.3b), Kasse aus. */
export function bankLink(values: Partial<DepotBankLink> = {}): DepotBankLink {
  return {
    connection_id: 3,
    account_id: 11,
    cash_account_id: null,
    linked_at: '2026-12-08T09:00:00+01:00',
    ...values,
  };
}

/** Ein Eintrag im Verlauf eines Depots, standardmäßig ein Stand von der Bank. */
export function historyEntry(
  values: Partial<HistoryEntry> & Pick<HistoryEntry, 'version'>,
): HistoryEntry {
  return {
    source: 'bank',
    created_at: '2026-12-09T10:00:05+01:00',
    created_by: null,
    positions: 3,
    added: 1,
    changed: 1,
    removed: 0,
    ...values,
  };
}

export function challenge(values: Partial<BankChallenge> = {}): BankChallenge {
  return {
    kind: 'decoupled',
    text: 'Bitte den Abruf in der App der Bank freigeben.',
    deadline: '2026-12-09T10:05:00+01:00',
    number: 1,
    polling: true,
    has_image: false,
    image: null,
    ...values,
  };
}

export function sync(values: Partial<BankSync> = {}): BankSync {
  return {
    sync_id: SYNC_ID,
    connection_id: 3,
    state: 'started',
    changed_at: '2026-12-09T10:00:00+01:00',
    challenge: null,
    reason: null,
    text: null,
    accounts: [],
    ...values,
  };
}
