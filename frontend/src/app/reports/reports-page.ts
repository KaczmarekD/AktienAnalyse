import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatTooltipModule } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';

import {
  listDepotsResource,
  listDigestsResource,
  listReportSubscriptionsResource,
} from '../api/@angular/common.gen';
import {
  endReportSubscription,
  getDigest,
  pauseReportSubscription,
  previewReport,
  resumeReportSubscription,
  sendReportNow,
} from '../api/sdk.gen';
import type { DigestSummary, ReportSubscription } from '../api/types.gen';
import { detailOf } from '../depots/controls';
import { AuthStore } from '../shared/auth/auth.store';
import { DayTimePipe } from '../shared/format';
import { loaded, loadError } from '../shared/resource';
import { ConfirmData, ConfirmDialog } from '../shared/ui/confirm-dialog';
import { AppIcon } from '../shared/ui/icon';
import { Notice, NoticeBox } from '../shared/ui/notice';
import { PageHeader } from '../shared/ui/page-header';
import { AppSection } from '../shared/ui/section';
import { AppState } from '../shared/ui/state';
import { Term } from '../shared/ui/term';
import { describeSchedule, MODULES, REPORT_CONTROLS, STATUS, STATUS_TIP } from './controls';
import { DigestView, DigestViewDialog } from './digest-view-dialog';
import { SubscriptionDialog, SubscriptionDialogData } from './subscription-dialog';

/** Was eine Anfrage des Clients zurückgibt, soweit die Seite es braucht. */
interface Outcome {
  data?: unknown;
  error?: unknown;
  response?: { status: number };
}

/** Antworten des web-api mit Grund in ``detail``. */
const REASONED = new Set([404, 409, 422, 503]);

/**
 * Wie groß der Dialog mit der Mail ist; nur hier. Breit genug für die Tabellen der Mail, hoch
 * genug für ``.mail-frame`` mit 70 % der Fensterhöhe wie im Lauf-Detail (F33).
 */
const VIEW_DIALOG = { width: '960px', maxWidth: '95vw', maxHeight: '95vh' } as const;

/**
 * Berichte (/reports, D7.6b, BER-01 bis BER-08): die eigenen Abos der Depotberichte als Karten mit
 * Termin, Depots, Bausteinen, Adresse und nächstem Termin. Je Abo „Vorschau“ (ohne Versand),
 * „Jetzt senden“, Bearbeiten, Pausieren oder Fortsetzen und Beenden (mit Rückfrage). Darunter das
 * Archiv der verschickten Berichte; Vorschau und Archiv zeigen die Mail abgeschottet im
 * ``iframe``. Kein Bericht sagt „kaufen“ oder „verkaufen“.
 *
 * Seit der UI-Sichtung 12/2026: Ohne bestätigte Mail-Adresse warnt die Seite mit Link zum Konto,
 * „Neues Abo“, „Fortsetzen“ und „Jetzt senden“ sind dann gesperrt (F17). Jede Karte zeigt dieselben
 * Buttons in derselben Reihenfolge, gesperrte nennen den Grund im Tooltip; die Rückmeldung hat
 * einen festen Platz, damit nichts verrutscht (F30).
 */
@Component({
  selector: 'app-reports-page',
  imports: [
    AppIcon,
    AppSection,
    AppState,
    DayTimePipe,
    MatButtonModule,
    MatTooltipModule,
    NoticeBox,
    PageHeader,
    RouterLink,
    Term,
  ],
  templateUrl: './reports-page.html',
  styleUrl: './reports-page.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ReportsPage {
  private readonly dialog = inject(MatDialog);
  private readonly auth = inject(AuthStore);
  protected readonly controls = REPORT_CONTROLS;
  protected readonly status = STATUS;
  protected readonly statusTip = STATUS_TIP;

  private readonly subscriptionsResource = listReportSubscriptionsResource(() => ({}));
  protected readonly subscriptions = computed(() => loaded(this.subscriptionsResource));
  protected readonly subscriptionsError = computed(() =>
    loadError(this.subscriptionsResource, 'Keine Abos gefunden.'),
  );
  private readonly depotsResource = listDepotsResource(() => ({}));
  private readonly depots = computed(() => loaded(this.depotsResource) ?? []);
  private readonly digestsResource = listDigestsResource(() => ({}));
  protected readonly digests = computed(() => loaded(this.digestsResource));
  protected readonly digestsError = computed(() =>
    loadError(this.digestsResource, 'Kein Bericht gefunden.'),
  );

  /** Die ID des Abos, an dem gerade eine Aktion läuft. */
  protected readonly busy = signal<number | undefined>(undefined);
  protected readonly notice = signal<Notice | undefined>(undefined);

  /** F17: Berichte gehen an die bestätigte Adresse des Kontos; ohne sie kein aktives Abo. */
  protected readonly hasEmail = computed(() => !!this.auth.user()?.email);
  protected readonly pendingEmail = computed(() => !!this.auth.user()?.pending_email);

  /** Warum eine Aktion an diesem Abo gesperrt ist, sonst ``undefined``. */
  protected locked(
    subscription: ReportSubscription,
    action: 'any' | 'send' | 'resume',
  ): string | undefined {
    if (this.busy() === subscription.id) {
      return REPORT_CONTROLS.busy;
    }
    if (action === 'send' && subscription.status !== 'active') {
      return REPORT_CONTROLS.pausedSend;
    }
    if (action !== 'any' && !this.hasEmail()) {
      return REPORT_CONTROLS.noEmail;
    }
    return undefined;
  }

  protected schedule(subscription: ReportSubscription): string {
    return describeSchedule(subscription.schedule);
  }

  protected depotNames(subscription: ReportSubscription): string {
    if (subscription.depot_ids.length === 0) {
      return 'alle eigenen';
    }
    const names = new Map(this.depots().map((depot) => [depot.id, depot.name]));
    return subscription.depot_ids.map((id) => names.get(id) ?? `Depot ${id}`).join(', ');
  }

  protected modules(subscription: ReportSubscription): string {
    return subscription.modules.map((key) => MODULES[key].label).join(', ');
  }

  protected create(): void {
    // disabledInteractive: Der Button bleibt fokussierbar, ein Klick darf dann nichts tun
    if (!this.hasEmail()) {
      return;
    }
    this.openSubscription({ depots: this.depots() }, 'Abo angelegt.');
  }

  protected edit(subscription: ReportSubscription): void {
    if (this.locked(subscription, 'any')) {
      return;
    }
    this.openSubscription({ subscription, depots: this.depots() }, 'Abo gespeichert.');
  }

  private openSubscription(data: SubscriptionDialogData, done: string): void {
    this.dialog
      .open<SubscriptionDialog, SubscriptionDialogData, ReportSubscription>(SubscriptionDialog, {
        data,
        autoFocus: 'first-tabbable',
      })
      .afterClosed()
      .subscribe((saved) => {
        if (saved) {
          this.notice.set({ text: done });
          this.subscriptionsResource.reload();
        }
      });
  }

  protected async preview(subscription: ReportSubscription): Promise<void> {
    if (this.locked(subscription, 'any')) {
      return;
    }
    this.start(subscription);
    const result = await previewReport({ path: { subscription_id: subscription.id } });
    this.busy.set(undefined);
    if (result.data) {
      this.show({ heading: 'Vorschau des Berichts', ...result.data });
      return;
    }
    this.fail(result, 'Die Vorschau hat nicht geklappt.');
  }

  protected async sendNow(subscription: ReportSubscription): Promise<void> {
    if (this.locked(subscription, 'send')) {
      return;
    }
    this.start(subscription);
    const result = await sendReportNow({ path: { subscription_id: subscription.id } });
    this.busy.set(undefined);
    if (result.data) {
      this.notice.set({
        text: `Der Bericht ist angefordert und kommt in einigen Minuten an ${subscription.recipient ?? 'deine Adresse'}. Danach steht er im Archiv.`,
      });
      return;
    }
    if (result.response?.status === 429) {
      this.notice.set({
        text: 'In dieser Minute ist schon ein Bericht angefordert. Versuche es gleich noch einmal.',
        error: true,
      });
      return;
    }
    this.fail(result, 'Der Bericht konnte nicht angefordert werden.');
  }

  protected async pause(subscription: ReportSubscription): Promise<void> {
    if (this.locked(subscription, 'any')) {
      return;
    }
    this.start(subscription);
    const result = await pauseReportSubscription({ path: { subscription_id: subscription.id } });
    this.changed(result, 'Abo pausiert. Bis zum Fortsetzen kommt kein Bericht.');
  }

  protected async resume(subscription: ReportSubscription): Promise<void> {
    if (this.locked(subscription, 'resume')) {
      return;
    }
    this.start(subscription);
    const result = await resumeReportSubscription({ path: { subscription_id: subscription.id } });
    this.changed(result, 'Abo fortgesetzt.');
  }

  protected end(subscription: ReportSubscription): void {
    if (this.locked(subscription, 'any')) {
      return;
    }
    const data: ConfirmData = {
      title: 'Abo beenden?',
      text: `Für „${this.schedule(subscription)}“ kommt kein Bericht mehr. Ein beendetes Abo lässt sich nicht fortsetzen; das Archiv bleibt.`,
      confirm: 'Beenden',
      confirmTip: REPORT_CONTROLS.endConfirm,
      cancelTip: REPORT_CONTROLS.endCancel,
    };
    this.dialog
      .open<ConfirmDialog, ConfirmData, boolean>(ConfirmDialog, { data })
      .afterClosed()
      .subscribe((yes) => {
        if (yes) {
          void this.endNow(subscription);
        }
      });
  }

  private async endNow(subscription: ReportSubscription): Promise<void> {
    this.start(subscription);
    const result = await endReportSubscription({ path: { subscription_id: subscription.id } });
    this.changed(result, 'Abo beendet.');
  }

  protected async open(digest: DigestSummary): Promise<void> {
    this.notice.set(undefined);
    const result = await getDigest({ path: { digest_id: digest.id } });
    if (result.data) {
      this.show({ heading: 'Bericht aus dem Archiv', ...result.data });
      return;
    }
    this.fail(result, 'Der Bericht konnte nicht geladen werden.');
  }

  protected reloadArchive(): void {
    this.digestsResource.reload();
  }

  private start(subscription: ReportSubscription): void {
    this.busy.set(subscription.id);
    this.notice.set(undefined);
  }

  private show(view: DigestView): void {
    this.dialog.open<DigestViewDialog, DigestView>(DigestViewDialog, {
      data: view,
      ...VIEW_DIALOG,
    });
  }

  private changed(result: Outcome, done: string): void {
    this.busy.set(undefined);
    if (result.data) {
      this.notice.set({ text: done });
      this.subscriptionsResource.reload();
      return;
    }
    this.fail(result, 'Das hat nicht geklappt.');
  }

  /**
   * Der Grund vom Server (beendet, ohne Adresse, ohne Depots, Nachbar fehlt), sonst die Frage
   * nach der Erreichbarkeit: Ohne web-api antwortet nginx ohne ``detail``.
   */
  private fail(result: Outcome, fallback: string): void {
    const status = result.response?.status;
    const reason =
      status !== undefined && REASONED.has(status) ? detailOf(result.error) : undefined;
    this.notice.set({
      text: `${fallback} ${reason ? sentence(reason) : 'Ist der Server erreichbar?'}`,
      error: true,
    });
  }
}

/** Der Grund vom Server als Satz mit Punkt. */
function sentence(text: string): string {
  return /[.!?]$/.test(text) ? text : `${text}.`;
}
