import { HttpTestingController } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { apiTestingProviders } from '../testing/api';
import { RANKING } from '../testing/fixtures';
import { LatestRanking } from './latest-ranking';
import { loaded } from './resource';

const LATEST = '/api/v1/ranking/latest';

async function flush(status = 200): Promise<void> {
  TestBed.tick();
  const request = TestBed.inject(HttpTestingController).expectOne(LATEST);
  if (status === 200) {
    request.flush(RANKING);
  } else {
    request.flush({ detail: 'x' }, { status, statusText: 'Fehler' });
  }
  await new Promise((resolve) => setTimeout(resolve));
  TestBed.tick();
}

describe('LatestRanking', () => {
  beforeEach(() => TestBed.configureTestingModule({ providers: apiTestingProviders() }));

  it('loads the latest ranking once for every view (F36)', async () => {
    const store = TestBed.inject(LatestRanking);
    const first = store.use();
    await flush();
    expect(loaded(store.use())?.scoring_run_id).toBe(RANKING.scoring_run_id);
    expect(store.use()).toBe(first);
    TestBed.tick();
    TestBed.inject(HttpTestingController).expectNone(LATEST);
  });

  it('loads again after an error when a view needs it', async () => {
    const store = TestBed.inject(LatestRanking);
    store.use();
    await flush(401);
    store.use();
    await flush();
    expect(loaded(store.use())?.scoring_run_id).toBe(RANKING.scoring_run_id);
  });
});
