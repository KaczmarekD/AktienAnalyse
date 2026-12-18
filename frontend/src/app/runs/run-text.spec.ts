import { scoredText, unscoredCount } from './run-text';

describe('scoredText', () => {
  const counts = { universe_size: 90, scored_count: 88, failed_count: 0 };

  it('keeps titles without composite apart from failed fetches (F03)', () => {
    expect(scoredText(counts, 'bewertet')).toBe('88 von 90 bewertet, 2 ohne Composite');
    expect(unscoredCount(counts)).toBe(2);
  });

  it('names failed fetches after the titles without composite', () => {
    expect(scoredText({ ...counts, scored_count: 87, failed_count: 1 })).toBe(
      '87 von 90, 2 ohne Composite, 1 fehlgeschlagen',
    );
  });

  it('says nothing more when every title has a composite', () => {
    expect(scoredText({ ...counts, scored_count: 90 }, 'bewertet')).toBe('90 von 90 bewertet');
  });

  it('shows a dash without counts', () => {
    expect(scoredText({ ...counts, scored_count: null })).toBe('–');
    expect(unscoredCount({ ...counts, universe_size: null })).toBe(0);
  });
});
