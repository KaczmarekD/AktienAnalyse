// Texte der Bankverbindungen (D9.4a, BANK-06 bis 08): kurz, ohne Rat zum Kauf, die Frist als
// Countdown und die Gründe eines gescheiterten Starts.
import {
  ACCOUNT_KIND,
  BANK_CONTROLS,
  CONNECTION_STATUS_TIP,
  READ_ONLY,
  remaining,
  startError,
  SYNC_REASON,
  SYNC_STATE,
} from './controls';

describe('remaining', () => {
  const at = (iso: string) => new Date(iso).getTime();
  const seen = at('2026-12-09T10:00:00+01:00');

  it('counts down in minutes and seconds, at most the five minutes of the fetch', () => {
    expect(remaining(null, seen, seen)).toBe('5:00');
    expect(remaining(null, seen, at('2026-12-09T10:04:51.400+01:00'))).toBe('0:09');
  });

  it('takes the deadline of the bank when it is earlier', () => {
    const bank = '2026-12-09T10:02:00+01:00';
    expect(remaining(bank, seen, seen)).toBe('2:00');
    expect(remaining('2026-12-09T10:30:00+01:00', seen, seen)).toBe('5:00');
  });

  it('stops at zero', () => {
    expect(remaining(null, seen, at('2026-12-09T10:07:00+01:00'))).toBe('0:00');
  });
});

describe('startError', () => {
  it('names the reason of the server where it has one', () => {
    expect(startError(403, 'Abrufe bei einer Bank nur über HTTPS')).toBe(
      'Abrufe bei einer Bank nur über HTTPS.',
    );
    expect(startError(409, 'Für diese Bankverbindung läuft schon ein Abruf')).toBe(
      'Für diese Bankverbindung läuft schon ein Abruf.',
    );
  });

  it('explains the limit and an unreachable gateway', () => {
    expect(startError(429, 'egal')).toContain('Höchstens drei Abrufe');
    expect(startError(503, undefined)).toContain('nicht erreichbar');
    expect(startError(502, undefined)).toContain('gerade nicht');
    expect(startError(undefined, undefined)).toContain('Ist der Server erreichbar?');
  });
});

describe('texts of the bank connections', () => {
  it('say that the system only reads', () => {
    expect(READ_ONLY).toBe('Nur lesender Zugriff. Dieses System kann keine Aufträge erteilen.');
  });

  it('stay short (at most 200 characters)', () => {
    const texts = [
      ...Object.values(BANK_CONTROLS),
      ...Object.values(CONNECTION_STATUS_TIP),
      ...Object.values(ACCOUNT_KIND).map((kind) => kind.tip),
      ...Object.values(SYNC_STATE),
      ...Object.values(SYNC_REASON),
    ];
    for (const text of texts) {
      expect(text.length, text).toBeLessThanOrEqual(200);
    }
  });

  it('never tell to buy or sell', () => {
    const texts = JSON.stringify([
      BANK_CONTROLS,
      CONNECTION_STATUS_TIP,
      ACCOUNT_KIND,
      SYNC_STATE,
      SYNC_REASON,
    ]).toLowerCase();
    expect(texts).not.toMatch(/\b(kaufen|verkaufen|kauf|verkauf)\b/);
  });
});
