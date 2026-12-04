// Der Termin eines Abos in einem Satz (D7.6b, BER-02): Art, Tag, Uhrzeit, fremde Zeitzone.
import { describeSchedule, MODULES, REPORT_CONTROLS, STATUS_TIP } from './controls';

describe('describeSchedule', () => {
  it('names kind, day and time', () => {
    expect(describeSchedule({ kind: 'daily', at: '06:30:00' })).toBe('täglich Mo bis Fr um 06:30');
    expect(describeSchedule({ kind: 'weekly', weekday: 4, at: '18:00:00' })).toBe(
      'wöchentlich am Freitag um 18:00',
    );
    expect(describeSchedule({ kind: 'every_n_days', every_days: 3, at: '07:00:00' })).toBe(
      'alle 3 Tage um 07:00',
    );
    expect(describeSchedule({ kind: 'monthly', day: 15, at: '07:00:00' })).toBe(
      'monatlich am 15. um 07:00',
    );
    expect(describeSchedule({ kind: 'quarterly', last_trading_day: true, at: '07:00:00' })).toBe(
      'quartalsweise am letzten Handelstag um 07:00',
    );
  });

  it('adds the time zone only when it is not Berlin', () => {
    expect(describeSchedule({ kind: 'daily', timezone: 'Europe/Berlin' })).toBe(
      'täglich Mo bis Fr um 07:00',
    );
    expect(describeSchedule({ kind: 'daily', timezone: 'America/New_York' })).toBe(
      'täglich Mo bis Fr um 07:00 (America/New_York)',
    );
  });
});

describe('texts of the reports page', () => {
  it('stay short (at most 200 characters)', () => {
    const texts = [
      ...Object.values(REPORT_CONTROLS),
      ...Object.values(STATUS_TIP),
      ...Object.values(MODULES).map((module) => module.tip),
    ];
    for (const text of texts) {
      expect(text.length, text).toBeLessThanOrEqual(200);
    }
  });

  it('never tell to buy or sell', () => {
    const texts = JSON.stringify([REPORT_CONTROLS, STATUS_TIP, MODULES]).toLowerCase();
    expect(texts).not.toMatch(/\b(kaufen|verkaufen|kauf|verkauf)\b/);
  });
});
