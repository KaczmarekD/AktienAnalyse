// LiveStore (P4.6): Versionen je Topic und Fortschritt laufender Runs aus den Server-Events.
import { TestBed } from '@angular/core/testing';
import { Dispatcher } from '@ngrx/signals/events';

import { LiveStore } from './live.store';
import { serverEvents } from './realtime.events';

function setup() {
  TestBed.configureTestingModule({});
  return { store: TestBed.inject(LiveStore), dispatcher: TestBed.inject(Dispatcher) };
}

const event = (topic: string, seq: number | null, type: string, data = {}) =>
  serverEvents.event({ op: 'event', topic, type, seq, data });

describe('LiveStore', () => {
  it('counts durable events and resync per topic', () => {
    const { store, dispatcher } = setup();
    dispatcher.dispatch(event('runs', 1, 'screening.run.requested'));
    dispatcher.dispatch(event('runs', 2, 'marketdata.snapshot.completed'));
    dispatcher.dispatch(event('ranking', 3, 'scoring.run.completed'));
    dispatcher.dispatch(serverEvents.resync({ topic: 'profiles' }));
    expect([store.runsVersion(), store.rankingVersion(), store.profilesVersion()]).toEqual([
      2, 1, 1,
    ]);
  });

  it('volatile progress does not count as a change', () => {
    const { store, dispatcher } = setup();
    dispatcher.dispatch(
      event('runs', null, 'marketdata.fetch.progressed', { runId: 3, done: 1, total: 90 }),
    );
    expect(store.runsVersion()).toBe(0);
  });

  it('progress comes with the fetch and goes with the end of the run', () => {
    const { store, dispatcher } = setup();
    dispatcher.dispatch(
      event('runs', null, 'marketdata.fetch.progressed', {
        runId: 3,
        done: 57,
        total: 90,
        symbol: 'SAP.DE',
      }),
    );
    dispatcher.dispatch(
      event('runs', null, 'marketdata.fetch.progressed', {
        runId: 4,
        done: 1,
        total: 90,
        symbol: 'ADS.DE',
      }),
    );
    expect(store.progress()[3]).toEqual({ done: 57, total: 90, symbol: 'SAP.DE' });

    dispatcher.dispatch(event('runs', 9, 'notification.report.sent', { runId: 3 }));
    dispatcher.dispatch(event('runs', 10, 'screening.run.failed', { runId: 4 }));
    expect(store.progress()).toEqual({});
  });

  it('remembers the latest state of each bank fetch, without counting it (D9.4a)', () => {
    const { store, dispatcher } = setup();
    const id = 'a'.repeat(32);
    dispatcher.dispatch(
      event('user:2', null, 'bank.sync.progressed', {
        syncId: id,
        state: 'started',
        changedAt: '2026-12-09T10:00:00+01:00',
      }),
    );
    dispatcher.dispatch(
      event('user:2', null, 'bank.sync.progressed', {
        syncId: id,
        state: 'challenge',
        changedAt: '2026-12-09T10:00:02+01:00',
        challenge: { number: 1 },
      }),
    );
    expect(store.bankSyncs()[id]).toEqual({
      state: 'challenge',
      changedAt: '2026-12-09T10:00:02+01:00',
    });
    expect(store.versions()['user:2']).toBeUndefined();
  });

  it('ignores a bank fetch without id', () => {
    const { store, dispatcher } = setup();
    dispatcher.dispatch(event('user:2', null, 'bank.sync.progressed', { state: 'done' }));
    expect(store.bankSyncs()).toEqual({});
  });
});
