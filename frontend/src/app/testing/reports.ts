// Antworten des web-api für die Tests der Seite „Berichte“ (D7.6b).
import type { DigestDocument, DigestSummary, ReportSubscription } from '../api/types.gen';

export function subscription(
  values: Partial<ReportSubscription> & Pick<ReportSubscription, 'id'>,
): ReportSubscription {
  return {
    alerts: false,
    changed_at: '2026-12-01T09:00:00+01:00',
    created_at: '2026-12-01T09:00:00+01:00',
    depot_ids: [],
    modules: ['overview', 'hints', 'news'],
    next_due: '2026-12-07T07:00:00+01:00',
    recipient: 'anna@example.org',
    schedule: { kind: 'weekly', weekday: 0, at: '07:00:00', timezone: 'Europe/Berlin' },
    status: 'active',
    version: 1,
    ...values,
  };
}

export function digestSummary(
  values: Partial<DigestSummary> & Pick<DigestSummary, 'id'>,
): DigestSummary {
  return {
    created_at: '2026-11-30T07:00:12+01:00',
    delivered: true,
    period_from: '2026-11-23T07:00:00+01:00',
    period_to: '2026-11-30T07:00:00+01:00',
    slot_id: 17,
    subject: 'Depotbericht 30.11.2026',
    subscription_id: 4,
    ...values,
  };
}

export function digestDocument(
  values: Partial<DigestDocument> & Pick<DigestDocument, 'id'>,
): DigestDocument {
  return {
    ...digestSummary(values),
    csv_filename: 'depotbericht-2026-11-30.csv',
    html: '<h1>Depotbericht</h1>',
    ...values,
  };
}
