import {
  ChangeDetectionStrategy,
  Component,
  computed,
  DestroyRef,
  effect,
  ElementRef,
  inject,
  InjectionToken,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatTooltipModule } from '@angular/material/tooltip';
import { filter } from 'rxjs';

import { answerSync, cancelSync, depotHistory, getSync, startSync } from '../api/sdk.gen';
import type { BankConnection, BankSync, HistoryEntry } from '../api/types.gen';
import { detailOf } from '../depots/controls';
import { DayPipe } from '../shared/format';
import { LiveStore } from '../shared/realtime/live.store';
import { FORM_FIELD_DEFAULTS } from '../shared/ui/form-field';
import { AppIcon } from '../shared/ui/icon';
import { Notice, NoticeBox } from '../shared/ui/notice';
import {
  ACCOUNT_KIND,
  BANK_CONTROLS,
  READ_ONLY,
  remaining,
  startError,
  SYNC_REASON,
  SYNC_STATE,
} from './controls';

/** D9.4b: das verknüpfte Depot, für das der Dialog abruft, mit seinem Stand davor. */
export interface SyncDepot {
  id: number;
  name: string;
  /** Der Depotstand vor dem Abruf; ein neuer von der Bank hat eine höhere Nummer. */
  version: number;
  /** Das verknüpfte Depotkonto. */
  accountId: number;
}

/** Die Verbindung, für die der Dialog abruft, und der Name ihrer Bank. */
export interface SyncDialogData {
  connection: BankConnection;
  bank: string;
  /** Aus dem Depot (D9.4b): Am Ende zeigt der Dialog dessen neuen Depotstand. */
  depot?: SyncDepot;
}

/** Takt und Umgebung des Dialogs; Tests setzen eigene Werte. */
export interface SyncEnvironment {
  /** Abstand der Abfragen von ``GET /bank/syncs/{id}``, solange der Abruf läuft. */
  pollMs: number;
  /** Takt des Countdowns. */
  tickMs: number;
  now: () => number;
  /** Ein sicherer Kontext (HTTPS oder localhost); nur dann nimmt der Dialog eine PIN an. */
  secure: () => boolean;
  /**
   * D9.4b: So lange wartet er nach dem Abruf auf den neuen Depotstand; hängt eine Anfrage,
   * gibt er nach ``takeoverMs`` plus ``pollMs`` auf.
   */
  takeoverMs: number;
}

export const SYNC_ENVIRONMENT = new InjectionToken<SyncEnvironment>('SYNC_ENVIRONMENT', {
  providedIn: 'root',
  factory: () => ({
    pollMs: 2000,
    tickMs: 1000,
    now: () => Date.now(),
    secure: () => globalThis.isSecureContext === true,
    takeoverMs: 20_000,
  }),
});

const RUNNING = new Set<BankSync['state']>(['started', 'challenge']);

/**
 * D9.4b: Was aus dem Abruf im Depot wurde. ``waiting``: portfolio hat den Bestand noch nicht
 * übernommen; ``saved``: ein neuer Depotstand von der Bank; ``missing``: keiner in der Frist;
 * ``unreachable``: Der Verlauf war in der Frist nie zu lesen; ``absent``: Die Bank hat das
 * verknüpfte Depotkonto nicht genannt.
 */
type Takeover = 'waiting' | 'saved' | 'missing' | 'unreachable' | 'absent';

/** Der Abruf ist weg, etwa nach einem Neustart von depot-gateway (404 auf den Stand). */
const GONE = 'Diesen Abruf gibt es nicht mehr. Bitte neu starten.';

/**
 * Dialog „Bestand abrufen“ (D9.4a, BANK-04, 06, 07). Zuerst die PIN: ein Passwortfeld ohne
 * Autovervollständigen, nur in einem sicheren Kontext; der Dialog liest sie beim Abschicken aus
 * dem Feld, leert es sofort und hält sie nirgends fest. Dann der Stand des Abrufs: verbinden,
 * Freigabe in der App der Bank mit Countdown (fragt depot-gateway selbst nach, wartet der Dialog,
 * sonst „Freigegeben“), bei chipTAN Text, Bild und TAN-Feld, am Ende die Konten oder der Grund.
 * Den Stand holt er im Takt ``pollMs``; meldet der WebSocket einen neuen (``bank.sync.progressed``
 * an ``user:<id>``), sofort. Solange der Abruf läuft, schließt nur „Abbrechen“ den Dialog (oder
 * „Schließen“, wenn der Server nicht antwortet); Escape und ein Klick daneben geben danach den
 * Stand zurück wie „Schließen“. Verschwindet der Dialog trotzdem mitten im Abruf (Navigation),
 * bricht er ihn ab. Endet die Sitzung (401), schließt er sich. Aus dem Depot (D9.4b, ``depot``)
 * wartet er nach dem Abruf im selben Takt bis ``takeoverMs`` auf den neuen Depotstand von der
 * Bank und zeigt den Abgleich zum vorigen (neu, geändert, entfallen, gleich) oder sagt, dass
 * keiner kam (etwa wegen einer abgelehnten Zeile, die portfolio nur ins Log schreibt). Neu ist
 * ein Stand über dem höchsten, den der Verlauf beim Start hatte (nicht dem der Seite, die älter
 * sein kann). Solange er wartet, schließt er nicht: Die Seite lädt erst danach neu.
 */
@Component({
  selector: 'app-sync-dialog',
  imports: [
    AppIcon,
    DayPipe,
    MatButtonModule,
    MatDialogModule,
    MatFormFieldModule,
    MatInputModule,
    MatTooltipModule,
    NoticeBox,
  ],
  providers: [FORM_FIELD_DEFAULTS],
  template: `
    <h2 mat-dialog-title>Bestand abrufen</h2>
    <mat-dialog-content>
      <p class="lead">
        <strong>{{ data.connection.label }}</strong> · {{ data.bank }} ·
        {{ data.connection.login_name }}
      </p>
      @if (data.depot; as depot) {
        <p data-target-depot>
          Für das Depot „{{ depot.name }}“: Der Bestand der Bank wird dort ein neuer Depotstand.
        </p>
      }
      <p class="notice" data-read-only="dialog">
        <app-icon name="info" />
        {{ readOnly }}
      </p>
      @if (sync(); as sync) {
        <section class="state" role="status" [attr.data-state]="sync.state">
          <h3>{{ states[sync.state] }}</h3>
          @switch (sync.state) {
            @case ('started') {
              <p class="progress">
                <app-icon name="progress_activity" spin />
                Bitte warten, das dauert meist einige Sekunden.
              </p>
            }
            @case ('challenge') {
              @if (sync.challenge; as challenge) {
                @if (challenge.kind === 'decoupled') {
                  <p><strong>Bitte in der App der Bank freigeben.</strong></p>
                  <p data-challenge-text>{{ challenge.text }}</p>
                } @else {
                  <p data-challenge-text>{{ challenge.text }}</p>
                  @if (challenge.image) {
                    <img
                      data-challenge-image
                      [src]="'data:image/png;base64,' + challenge.image"
                      alt="Grafik der Bank für die TAN"
                    />
                  }
                  <mat-form-field>
                    <mat-label>TAN</mat-label>
                    <input
                      #tan
                      matInput
                      data-field="tan"
                      autocomplete="off"
                      inputmode="numeric"
                      spellcheck="false"
                      maxlength="64"
                      [disabled]="answeredCurrent()"
                      (input)="tanFilled.set(tan.value !== '')"
                      (keydown.enter)="sendTan()"
                    />
                  </mat-form-field>
                }
                <p class="hint" data-countdown>Frist: noch {{ countdown() }} Minuten</p>
                @if (answeredCurrent()) {
                  <p class="hint" data-answered>Antwort gesendet. Die Bank prüft sie …</p>
                }
                @if (challenge.kind === 'decoupled' && challenge.polling) {
                  <p class="hint">Der Abruf geht weiter, sobald du freigegeben hast.</p>
                }
              }
            }
            @case ('done') {
              @if (sync.accounts.length === 0) {
                <p>Die Bank hat keine Konten genannt.</p>
              } @else {
                <p>Diese Konten hat die Bank genannt:</p>
                <ul class="divided-list">
                  @for (account of sync.accounts; track account.id) {
                    <li [attr.data-account]="account.id">
                      <span>{{ account.masked }}</span>
                      <span class="badge badge--muted">{{ kinds[account.kind].label }}</span>
                      <span class="hint">gesehen seit {{ account.first_seen_at | day }}</span>
                    </li>
                  }
                </ul>
              }
              @if (takeover(); as takeover) {
                <div class="takeover" [attr.data-takeover]="takeover">
                  @switch (takeover) {
                    @case ('waiting') {
                      <p class="progress">
                        <app-icon name="progress_activity" spin />
                        Das Depot übernimmt den Bestand …
                      </p>
                    }
                    @case ('saved') {
                      @if (saved(); as entry) {
                        <p>
                          <strong
                            >Neuer Depotstand {{ entry.version }} in „{{
                              data.depot?.name
                            }}“:</strong
                          >
                          {{ changes(entry) }}
                        </p>
                      }
                    }
                    @case ('unreachable') {
                      <p class="notice notice--error">
                        Die Depots sind gerade nicht erreichbar. Ob ein neuer Depotstand kam, zeigt
                        später der Verlauf.
                      </p>
                    }
                    @case ('missing') {
                      <p class="notice notice--error">
                        Kein neuer Depotstand in „{{ data.depot?.name }}“. Das Depot übernimmt einen
                        Bestand nur, wenn es jede Position erkennt; die bisherigen Depotstände
                        bleiben. Kommt er später, steht er im Verlauf.
                      </p>
                    }
                    @case ('absent') {
                      <p class="notice">
                        Die Bank hat das verknüpfte Depotkonto nicht genannt. Das Depot bleibt, wie
                        es ist.
                      </p>
                    }
                  }
                </div>
              }
            }
            @case ('failed') {
              <p class="notice notice--error" data-reason>{{ reason(sync) }}</p>
            }
            @case ('cancelled') {
              <p>Der Abruf ist abgebrochen. Bei der Bank hat sich nichts geändert.</p>
            }
          }
        </section>
      } @else {
        <mat-form-field>
          <mat-label>PIN</mat-label>
          <input
            #pin
            matInput
            type="password"
            data-field="pin"
            autocomplete="off"
            maxlength="64"
            [disabled]="!secure"
            (input)="pinFilled.set(pin.value !== '')"
            (keydown.enter)="start()"
          />
          <mat-hint>Die PIN geht nur an die Bank und wird nie gespeichert.</mat-hint>
        </mat-form-field>
        @if (!secure) {
          <p class="notice notice--error" data-insecure>
            Die PIN nur über eine sichere Verbindung (HTTPS). Bitte die Seite über HTTPS öffnen.
          </p>
        }
      }
      @if (stale()) {
        <p class="hint" role="status" data-stale>
          Der Stand ist gerade nicht abrufbar. Der Dialog fragt weiter.
        </p>
      }
      <app-notice [notice]="notice()" />
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      @if (!sync()) {
        <button
          matButton
          type="button"
          [mat-dialog-close]="undefined"
          data-action="cancel"
          [disabled]="busy()"
          [matTooltip]="controls.closeIdle"
        >
          Abbrechen
        </button>
        <button
          matButton="filled"
          type="button"
          data-action="start"
          [disabled]="busy() || !pinFilled() || !secure"
          [matTooltip]="controls.start"
          (click)="start()"
        >
          {{ busy() ? 'Startet …' : 'Abrufen' }}
        </button>
      } @else if (running()) {
        @if (stale()) {
          <button
            matButton
            type="button"
            data-action="close"
            [matTooltip]="controls.closeStale"
            (click)="close()"
          >
            Schließen
          </button>
        }
        <button
          matButton
          type="button"
          data-action="abort"
          [disabled]="busy()"
          [matTooltip]="controls.abort"
          (click)="abort()"
        >
          Abbrechen
        </button>
        @if (waitsForConfirm() && !answeredCurrent()) {
          <button
            matButton="filled"
            type="button"
            data-action="confirm"
            [disabled]="busy()"
            [matTooltip]="controls.confirm"
            (click)="confirm()"
          >
            Freigegeben
          </button>
        }
        @if (waitsForTan()) {
          <button
            matButton="filled"
            type="button"
            data-action="send-tan"
            [disabled]="busy() || !tanFilled() || answeredCurrent()"
            [matTooltip]="controls.sendTan"
            (click)="sendTan()"
          >
            TAN senden
          </button>
        }
      } @else {
        <button
          matButton="filled"
          type="button"
          data-action="close"
          [disabled]="takeover() === 'waiting'"
          [matTooltip]="controls.close"
          (click)="close()"
        >
          Schließen
        </button>
      }
    </mat-dialog-actions>
  `,
  styles: `
    mat-dialog-content {
      display: flex;
      flex-direction: column;
      gap: var(--va-space-sm);
    }

    p,
    h3 {
      margin: 0;
    }

    h3 {
      font: var(--mat-sys-title-medium);
    }

    .state {
      display: flex;
      flex-direction: column;
      gap: var(--va-space-sm);
    }

    .progress {
      display: flex;
      gap: var(--va-space-sm);
      align-items: center;
    }

    img {
      align-self: flex-start;
      max-width: 100%;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SyncDialog {
  private readonly ref = inject<MatDialogRef<SyncDialog, BankSync | undefined>>(MatDialogRef);
  protected readonly data = inject<SyncDialogData>(MAT_DIALOG_DATA);
  private readonly environment = inject(SYNC_ENVIRONMENT);
  private readonly live = inject(LiveStore);
  protected readonly controls = BANK_CONTROLS;
  protected readonly readOnly = READ_ONLY;
  protected readonly states = SYNC_STATE;
  protected readonly kinds = ACCOUNT_KIND;
  protected readonly secure = this.environment.secure();

  private readonly pinInput = viewChild<ElementRef<HTMLInputElement>>('pin');
  private readonly tanInput = viewChild<ElementRef<HTMLInputElement>>('tan');
  protected readonly pinFilled = signal(false);
  protected readonly tanFilled = signal(false);
  protected readonly sync = signal<BankSync | undefined>(undefined);
  protected readonly busy = signal(false);
  /** Fehler einer Aktion (Start, Antwort, Abbruch); bleibt bis zur nächsten Aktion. */
  protected readonly notice = signal<Notice | undefined>(undefined);
  /** Die letzte Abfrage des Stands ist gescheitert; der Dialog fragt weiter. */
  protected readonly stale = signal(false);

  protected readonly running = computed(() => {
    const sync = this.sync();
    return sync !== undefined && RUNNING.has(sync.state);
  });
  protected readonly waitsForConfirm = computed(() => {
    const challenge = this.sync()?.challenge;
    return challenge?.kind === 'decoupled' && !challenge.polling;
  });
  protected readonly waitsForTan = computed(() => this.sync()?.challenge?.kind === 'tan');
  /** Die Nummer der Freigabe, auf die der Dialog schon geantwortet hat. */
  private readonly answered = signal<number | undefined>(undefined);
  /** Auf die gezeigte Freigabe ist schon geantwortet: kein zweites „Freigegeben“ (409). */
  protected readonly answeredCurrent = computed(() => {
    const number = this.sync()?.challenge?.number;
    return number !== undefined && number === this.answered();
  });
  /**
   * Escape und ein Klick daneben schließen: nicht während einer Anfrage, nicht im Abruf und nicht,
   * solange er auf den Depotstand wartet.
   */
  private readonly closable = computed(
    () => !this.busy() && (!this.running() || this.stale()) && this.takeover() !== 'waiting',
  );

  /** Wann der Dialog die aktuelle Freigabe zuerst sah; der Countdown rechnet ab dort. */
  private readonly seen = signal({ number: 0, at: 0 });
  private readonly now = signal(this.environment.now());
  protected readonly countdown = computed(() => {
    const challenge = this.sync()?.challenge;
    return challenge ? remaining(challenge.deadline, this.seen().at, this.now()) : '';
  });

  /** D9.4b: was aus dem Abruf im Depot wurde, und der neue Depotstand. */
  protected readonly takeover = signal<Takeover | undefined>(undefined);
  protected readonly saved = signal<HistoryEntry | undefined>(undefined);
  private takeoverUntil = 0;
  private takeoverPoll: ReturnType<typeof setTimeout> | undefined;
  /** Gibt auf, wenn eine Anfrage an den Verlauf hängt. */
  private takeoverGuard: ReturnType<typeof setTimeout> | undefined;
  /** Der höchste Depotstand vor dem Abruf, laut Verlauf beim Start. */
  private baseline: number | undefined;
  /** Mindestens eine Anfrage an den Verlauf hat nach dem Abruf geantwortet. */
  private historyRead = false;

  private readonly syncId = computed(() => this.sync()?.sync_id);
  private poll: ReturnType<typeof setTimeout> | undefined;
  private tick: ReturnType<typeof setInterval> | undefined;
  private fetching = false;
  private again = false;
  private closed = false;
  /** Die Sitzung ist abgelaufen (401); dann bricht der Dialog beim Schließen nichts mehr ab. */
  private signedOut = false;

  constructor() {
    // Schließen nur über den Dialog selbst: so kommt der Stand immer zur Seite zurück
    this.ref.disableClose = true;
    this.ref
      .backdropClick()
      .pipe(takeUntilDestroyed())
      .subscribe(() => this.dismiss());
    this.ref
      .keydownEvents()
      .pipe(
        filter((event) => event.key === 'Escape'),
        takeUntilDestroyed(),
      )
      .subscribe(() => this.dismiss());
    inject(DestroyRef).onDestroy(() => {
      this.closed = true;
      clearTimeout(this.poll);
      clearTimeout(this.takeoverPoll);
      clearTimeout(this.takeoverGuard);
      clearInterval(this.tick);
      const id = this.syncId();
      if (id !== undefined && this.running() && !this.signedOut) {
        void cancelSync({ path: { sync_id: id } });
      }
    });
    // Der WebSocket meldet einen neuen Stand: sofort holen (ohne Bild meldet er ihn nicht ganz)
    effect(() => {
      const id = this.syncId();
      const stamp = id === undefined ? undefined : this.live.bankSyncs()[id];
      if (stamp === undefined) {
        return;
      }
      untracked(() => {
        const current = this.sync();
        if (stamp.state !== current?.state || stamp.changedAt !== current.changed_at) {
          void this.refresh();
        }
      });
    });
  }

  /** Der Abgleich zum vorigen Depotstand, als Satz. */
  protected changes(entry: HistoryEntry): string {
    const same = Math.max(0, entry.positions - entry.added - entry.changed);
    return `${entry.added} neu, ${entry.changed} geändert, ${entry.removed} entfallen, ${same} gleich.`;
  }

  protected reason(sync: BankSync): string {
    return sync.text ?? (sync.reason ? SYNC_REASON[sync.reason] : 'Der Abruf ist gescheitert.');
  }

  /**
   * Liest die PIN aus dem Feld, leert es und startet; die PIN bleibt nirgends stehen. Für ein
   * Depot liest er vorher im Verlauf, welcher Depotstand der letzte ist.
   */
  protected async start(): Promise<void> {
    const input = this.pinInput()?.nativeElement;
    if (!input || input.value === '' || !this.secure || this.busy()) {
      return;
    }
    const pin = input.value;
    input.value = '';
    this.pinFilled.set(false);
    this.busy.set(true);
    this.notice.set(undefined);
    const depot = this.data.depot;
    if (depot) {
      const before = await depotHistory({ path: { depot_id: depot.id } });
      if (this.closed || this.unauthorized(before.response?.status)) {
        return;
      }
      // Ohne Verlauf gilt der Stand der Seite
      this.baseline = Math.max(depot.version, ...(before.data ?? []).map((e) => e.version));
    }
    const result = await startSync({
      path: { connection_id: this.data.connection.id },
      body: { pin },
    });
    this.busy.set(false);
    if (this.closed) {
      // Der Dialog ist weg (Navigation), der Abruf soll nicht ohne ihn weiterlaufen
      if (result.data && RUNNING.has(result.data.state)) {
        void cancelSync({ path: { sync_id: result.data.sync_id } });
      }
      return;
    }
    if (result.data) {
      this.show(result.data);
      return;
    }
    if (this.unauthorized(result.response?.status)) {
      return;
    }
    this.notice.set({
      text: startError(result.response?.status, detailOf(result.error)),
      error: true,
    });
  }

  /** Die Freigabe in der App ist erteilt; depot-gateway fragt nicht selbst nach. */
  protected async confirm(): Promise<void> {
    await this.answer({});
  }

  protected async sendTan(): Promise<void> {
    const input = this.tanInput()?.nativeElement;
    if (!input || input.value === '' || this.busy()) {
      return;
    }
    const tan = input.value;
    input.value = '';
    this.tanFilled.set(false);
    await this.answer({ tan });
  }

  private async answer(body: { tan?: string }): Promise<void> {
    const id = this.syncId();
    if (id === undefined) {
      return;
    }
    const number = this.sync()?.challenge?.number;
    this.busy.set(true);
    this.notice.set(undefined);
    const result = await answerSync({ path: { sync_id: id }, body });
    this.busy.set(false);
    if (result.data) {
      this.answered.set(number);
      this.show(result.data);
      return;
    }
    if (this.unauthorized(result.response?.status)) {
      return;
    }
    this.notice.set({
      text: startError(result.response?.status, detailOf(result.error)),
      error: true,
    });
  }

  protected async abort(): Promise<void> {
    const id = this.syncId();
    if (id === undefined) {
      return;
    }
    this.busy.set(true);
    this.notice.set(undefined);
    const result = await cancelSync({ path: { sync_id: id } });
    this.busy.set(false);
    if (result.data) {
      this.show(result.data);
      return;
    }
    const status = result.response?.status;
    if (this.unauthorized(status)) {
      return;
    }
    if (status === undefined || status >= 500) {
      // Der Server antwortet nicht: „Schließen“ anbieten, der Abruf läuft dort ohnehin ab
      this.stale.set(true);
    }
    this.notice.set({
      text: startError(status, detailOf(result.error)),
      error: true,
    });
  }

  protected close(): void {
    this.ref.close(this.sync());
  }

  /** Escape oder ein Klick neben den Dialog. */
  private dismiss(): void {
    if (this.closable()) {
      this.close();
    }
  }

  /** 401: Die Sitzung ist abgelaufen, die Anmeldeseite folgt; der Dialog geht mit. */
  private unauthorized(status: number | undefined): boolean {
    if (status !== 401) {
      return false;
    }
    this.signedOut = true;
    this.close();
    return true;
  }

  /** Holt den Stand; läuft schon eine Abfrage, folgt danach noch eine. */
  private async refresh(): Promise<void> {
    const id = this.syncId();
    if (id === undefined || !this.running() || this.closed) {
      return;
    }
    if (this.fetching) {
      this.again = true;
      return;
    }
    this.fetching = true;
    const result = await getSync({ path: { sync_id: id } });
    this.fetching = false;
    if (this.closed) {
      return;
    }
    if (result.data) {
      this.show(result.data);
    } else if (this.unauthorized(result.response?.status)) {
      return;
    } else if (result.response?.status === 404) {
      const current = this.sync();
      if (current) {
        this.show({ ...current, state: 'failed', challenge: null, reason: null, text: GONE });
      }
      return;
    } else {
      this.stale.set(true);
      this.schedule();
    }
    if (this.again) {
      this.again = false;
      void this.refresh();
    }
  }

  /** Zeigt einen Stand; ein älterer als der gezeigte ändert nichts. */
  private show(sync: BankSync): void {
    const current = this.sync();
    if (this.closed) {
      return;
    }
    if (current && !RUNNING.has(current.state) && RUNNING.has(sync.state)) {
      return;
    }
    if (current && RUNNING.has(sync.state) && time(sync.changed_at) < time(current.changed_at)) {
      return;
    }
    this.stale.set(false);
    if (
      current &&
      (current.state !== sync.state || current.challenge?.number !== sync.challenge?.number)
    ) {
      // Ein neuer Schritt: Die Meldung zur alten Aktion gilt nicht mehr
      this.notice.set(undefined);
    }
    const challenge = sync.challenge;
    if (challenge && challenge.number !== this.seen().number) {
      const now = this.environment.now();
      this.seen.set({ number: challenge.number, at: now });
      this.now.set(now);
    }
    this.sync.set(sync);
    const running = RUNNING.has(sync.state);
    this.ticking(sync.state === 'challenge');
    if (running) {
      this.schedule();
    } else {
      clearTimeout(this.poll);
    }
    if (sync.state === 'done') {
      this.awaitDepot(sync);
    }
  }

  /** D9.4b: nach dem Abruf auf den neuen Depotstand des verknüpften Depots warten (einmal). */
  private awaitDepot(sync: BankSync): void {
    const depot = this.data.depot;
    if (!depot || this.takeover() !== undefined) {
      return;
    }
    if (!sync.accounts.some((account) => account.id === depot.accountId)) {
      this.takeover.set('absent');
      return;
    }
    this.takeover.set('waiting');
    this.takeoverUntil = this.environment.now() + this.environment.takeoverMs;
    this.takeoverGuard = setTimeout(
      () => this.giveUp(),
      this.environment.takeoverMs + this.environment.pollMs,
    );
    void this.lookForState(depot);
  }

  /** Die Frist ist um: kein neuer Depotstand, oder der Verlauf war nie zu lesen. */
  private giveUp(): void {
    clearTimeout(this.takeoverPoll);
    clearTimeout(this.takeoverGuard);
    if (this.takeover() === 'waiting') {
      this.takeover.set(this.historyRead ? 'missing' : 'unreachable');
    }
  }

  /** Fragt den Verlauf des Depots nach einem neueren Stand von der Bank, bis zur Frist. */
  private async lookForState(depot: SyncDepot): Promise<void> {
    if (this.closed) {
      return;
    }
    const result = await depotHistory({ path: { depot_id: depot.id } });
    if (this.closed || this.unauthorized(result.response?.status)) {
      return;
    }
    if (this.takeover() !== 'waiting') {
      return; // die Frist ist schon um
    }
    this.historyRead ||= result.data !== undefined;
    const before = this.baseline ?? depot.version;
    const entry = result.data?.find((item) => item.source === 'bank' && item.version > before);
    if (entry) {
      clearTimeout(this.takeoverGuard);
      this.saved.set(entry);
      this.takeover.set('saved');
    } else if (this.environment.now() >= this.takeoverUntil) {
      this.giveUp();
    } else {
      this.takeoverPoll = setTimeout(() => void this.lookForState(depot), this.environment.pollMs);
    }
  }

  private schedule(): void {
    clearTimeout(this.poll);
    this.poll = setTimeout(() => void this.refresh(), this.environment.pollMs);
  }

  private ticking(on: boolean): void {
    if (on && this.tick === undefined) {
      this.tick = setInterval(() => this.now.set(this.environment.now()), this.environment.tickMs);
    } else if (!on && this.tick !== undefined) {
      clearInterval(this.tick);
      this.tick = undefined;
    }
  }
}

/** Zeitpunkt in Millisekunden; die Texte vergleichen sich nicht (Bruchteile von Sekunden). */
function time(iso: string): number {
  return new Date(iso).getTime();
}
