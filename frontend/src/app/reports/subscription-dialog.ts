import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatTooltipModule } from '@angular/material/tooltip';

import { createReportSubscription, updateReportSubscription } from '../api/sdk.gen';
import type { Depot, ReportScheduleV1, ReportSubscription } from '../api/types.gen';
import { detailOf } from '../depots/controls';
import { FORM_FIELD_DEFAULTS } from '../shared/ui/form-field';
import { Notice, NoticeBox } from '../shared/ui/notice';
import { KINDS, MODULES, REPORT_CONTROLS, type ReportModule, WEEKDAYS } from './controls';

/** Ohne Abo legt der Dialog eins an, mit Abo ändert er es (auf seine Version, ``If-Match``). */
export interface SubscriptionDialogData {
  subscription?: ReportSubscription;
  depots: readonly Depot[];
}

const MODULE_KEYS = Object.keys(MODULES) as ReportModule[];
const KIND_KEYS = Object.keys(KINDS) as ReportScheduleV1['kind'][];
const MONTH_DAYS = Array.from({ length: 28 }, (_, i) => i + 1);

/**
 * Dialog „Neues Abo“ und „Abo ändern“ (D7.6b, BER-01, 02, 03): Termin (Art, Tag, Uhrzeit), Depots
 * (keins gewählt: alle eigenen), Bausteine und seit D7.7 die Sofortmeldung (BER-10). Natives
 * ``select`` mit ``matNativeControl`` statt ``mat-select`` (Styleguide), seit F15 der UI-Sichtung
 * 12/2026 jedes Feld im ``mat-form-field`` und mit Tooltip; die Auswahl setzt ``[selected]`` je
 * Option, denn ``[value]`` am ``select`` greift, bevor die Optionen stehen. Er speichert selbst
 * und schließt sich mit dem Abo; scheitert es, bleibt er offen und nennt den Grund. Gesperrtes
 * Speichern nennt seinen Grund im Tooltip.
 */
@Component({
  selector: 'app-subscription-dialog',
  imports: [
    MatButtonModule,
    MatCheckboxModule,
    MatDialogModule,
    MatFormFieldModule,
    MatInputModule,
    MatTooltipModule,
    NoticeBox,
  ],
  providers: [FORM_FIELD_DEFAULTS],
  template: `
    <h2 mat-dialog-title>{{ subscription ? 'Abo ändern' : 'Neues Abo' }}</h2>
    <mat-dialog-content>
      <!-- F15: alle Felder als mat-form-field, Auswahl als natives select mit matNativeControl -->
      <div class="row">
        <mat-form-field>
          <mat-label>Intervall</mat-label>
          <select
            matNativeControl
            data-field="kind"
            [matTooltip]="controls.kind"
            (change)="kind.set(selectedKind($event))"
          >
            @for (key of kindKeys; track key) {
              <option [value]="key" [selected]="key === kind()">{{ kinds[key] }}</option>
            }
          </select>
        </mat-form-field>
        @if (kind() === 'weekly') {
          <mat-form-field>
            <mat-label>Wochentag</mat-label>
            <select
              matNativeControl
              data-field="weekday"
              [matTooltip]="controls.weekday"
              (change)="weekday.set(+selected($event))"
            >
              @for (day of weekdays; track $index) {
                <option [value]="$index" [selected]="$index === weekday()">{{ day }}</option>
              }
            </select>
          </mat-form-field>
        }
        @if (kind() === 'monthly' || kind() === 'quarterly') {
          <mat-form-field>
            <mat-label>Tag</mat-label>
            <select
              matNativeControl
              data-field="day"
              [matTooltip]="controls.day"
              (change)="dayChoice.set(selected($event))"
            >
              @for (day of monthDays; track day) {
                <option [value]="day" [selected]="'' + day === dayChoice()">{{ day }}.</option>
              }
              <option value="last" [selected]="dayChoice() === 'last'">letzter Handelstag</option>
            </select>
          </mat-form-field>
        }
        <mat-form-field>
          <mat-label>Uhrzeit</mat-label>
          <input
            matInput
            type="time"
            data-field="at"
            required
            [matTooltip]="controls.at"
            [value]="at()"
            (input)="at.set(value($event))"
          />
        </mat-form-field>
      </div>
      @if (kind() === 'every_n_days') {
        <div class="row">
          <mat-form-field>
            <mat-label>Alle wie viele Tage (1 bis 90)</mat-label>
            <input
              matInput
              type="number"
              min="1"
              max="90"
              data-field="every-days"
              [matTooltip]="controls.everyDays"
              [value]="everyDays()"
              (input)="everyDays.set(+value($event))"
            />
          </mat-form-field>
          <mat-form-field>
            <mat-label>Ab dem</mat-label>
            <input
              matInput
              type="date"
              data-field="anchor"
              [matTooltip]="controls.anchor"
              [value]="anchor()"
              (input)="anchor.set(value($event))"
            />
          </mat-form-field>
        </div>
      }
      <fieldset>
        <legend>Bausteine</legend>
        @for (key of moduleKeys; track key) {
          <mat-checkbox
            [attr.data-module]="key"
            [checked]="modules().includes(key)"
            [matTooltip]="moduleInfo[key].tip"
            (change)="toggleModule(key, $event.checked)"
            >{{ moduleInfo[key].label }}</mat-checkbox
          >
        }
      </fieldset>
      <fieldset>
        <legend>Sofortmeldung</legend>
        <mat-checkbox
          data-field="alerts"
          [checked]="alerts()"
          [matTooltip]="controls.alerts"
          (change)="alerts.set($event.checked)"
          >Bei neuem kritischem Hinweis oder neuer Ad-hoc-Mitteilung</mat-checkbox
        >
      </fieldset>
      <fieldset>
        <legend>Depots</legend>
        <p class="hint" [matTooltip]="controls.allDepots">Keins gewählt: alle eigenen zusammen.</p>
        @for (depot of depots; track depot.id) {
          <mat-checkbox
            [attr.data-depot]="depot.id"
            [checked]="depotIds().includes(depot.id)"
            [matTooltip]="controls.depot"
            (change)="toggleDepot(depot.id, $event.checked)"
            >{{ depot.name }}</mat-checkbox
          >
        }
      </fieldset>
      <app-notice [notice]="notice()" />
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button
        matButton
        type="button"
        [mat-dialog-close]="undefined"
        data-action="cancel"
        [matTooltip]="controls.cancel"
      >
        Abbrechen
      </button>
      <!-- disabledInteractive: Der Tooltip nennt den Grund, ein Klick tut nichts -->
      <button
        matButton="filled"
        type="button"
        data-action="save"
        disabledInteractive
        [disabled]="!!locked()"
        [matTooltip]="locked() ?? controls.save"
        (click)="save()"
      >
        {{ busy() ? 'Speichert …' : 'Speichern' }}
      </button>
    </mat-dialog-actions>
  `,
  styles: `
    mat-dialog-content {
      display: flex;
      flex-direction: column;
      gap: var(--va-space-sm);
    }

    .row {
      display: flex;
      flex-wrap: wrap;
      gap: var(--va-space-md);
      align-items: flex-start;
    }

    legend {
      color: var(--mat-sys-on-surface-variant);
      font: var(--mat-sys-label-large);
    }

    fieldset {
      display: flex;
      flex-wrap: wrap;
      gap: 0 var(--va-space-md);
      margin: 0;
      padding: var(--va-space-sm) 0 0;
      border: 0;
    }

    .hint {
      flex-basis: 100%;
      margin: 0;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class SubscriptionDialog {
  private readonly ref = inject<MatDialogRef<SubscriptionDialog, ReportSubscription>>(MatDialogRef);
  private readonly data = inject<SubscriptionDialogData>(MAT_DIALOG_DATA);
  protected readonly subscription = this.data.subscription;
  protected readonly depots = this.data.depots;
  protected readonly controls = REPORT_CONTROLS;
  protected readonly kinds = KINDS;
  protected readonly kindKeys = KIND_KEYS;
  protected readonly weekdays = WEEKDAYS;
  protected readonly monthDays = MONTH_DAYS;
  protected readonly moduleKeys = MODULE_KEYS;
  protected readonly moduleInfo = MODULES;

  private readonly schedule = this.subscription?.schedule;
  protected readonly kind = signal<ReportScheduleV1['kind']>(this.schedule?.kind ?? 'weekly');
  protected readonly weekday = signal(this.schedule?.weekday ?? 0);
  protected readonly dayChoice = signal(
    this.schedule?.last_trading_day ? 'last' : String(this.schedule?.day ?? 1),
  );
  protected readonly everyDays = signal(this.schedule?.every_days ?? 7);
  protected readonly anchor = signal(this.schedule?.anchor ?? today());
  protected readonly at = signal((this.schedule?.at ?? '07:00:00').slice(0, 5));
  protected readonly modules = signal<ReportModule[]>(
    this.subscription ? [...this.subscription.modules] : ['overview', 'hints', 'news'],
  );
  protected readonly depotIds = signal<number[]>([...(this.subscription?.depot_ids ?? [])]);
  protected readonly alerts = signal(this.subscription?.alerts ?? false);
  protected readonly busy = signal(false);
  protected readonly notice = signal<Notice | undefined>(undefined);

  /** Warum Speichern gesperrt ist, sonst ``undefined`` (Grund im Tooltip). */
  protected readonly locked = computed(() => {
    if (this.busy()) {
      return REPORT_CONTROLS.saving;
    }
    if (this.modules().length === 0) {
      return REPORT_CONTROLS.noModule;
    }
    return this.at() ? undefined : REPORT_CONTROLS.noTime;
  });

  protected readonly body = computed(() => ({
    depot_ids: this.depotIds(),
    modules: MODULE_KEYS.filter((key) => this.modules().includes(key)),
    alerts: this.alerts(),
    schedule: this.scheduleBody(),
  }));

  protected value(event: Event): string {
    return (event.target as HTMLInputElement).value;
  }

  protected selected(event: Event): string {
    return (event.target as HTMLSelectElement).value;
  }

  protected selectedKind(event: Event): ReportScheduleV1['kind'] {
    return this.selected(event) as ReportScheduleV1['kind'];
  }

  protected toggleModule(key: ReportModule, on: boolean): void {
    this.modules.update((list) => (on ? [...list, key] : list.filter((k) => k !== key)));
  }

  protected toggleDepot(id: number, on: boolean): void {
    this.depotIds.update((list) => (on ? [...list, id] : list.filter((d) => d !== id)));
  }

  private scheduleBody(): ReportScheduleV1 {
    const kind = this.kind();
    const base: ReportScheduleV1 = {
      kind,
      at: `${this.at()}:00`,
      timezone: this.schedule?.timezone ?? 'Europe/Berlin',
    };
    if (kind === 'weekly') {
      return { ...base, weekday: this.weekday() };
    }
    if (kind === 'every_n_days') {
      return { ...base, every_days: this.everyDays(), anchor: this.anchor() };
    }
    if (kind === 'monthly' || kind === 'quarterly') {
      return this.dayChoice() === 'last'
        ? { ...base, last_trading_day: true }
        : { ...base, day: Number(this.dayChoice()) };
    }
    return base;
  }

  protected async save(): Promise<void> {
    // disabledInteractive: Der Button bleibt fokussierbar, ein Klick darf dann nichts tun
    if (this.locked()) {
      return;
    }
    this.busy.set(true);
    this.notice.set(undefined);
    const body = this.body();
    const result = this.subscription
      ? await updateReportSubscription({
          path: { subscription_id: this.subscription.id },
          headers: { 'If-Match': `"${this.subscription.version}"` },
          body,
        })
      : await createReportSubscription({ body });
    this.busy.set(false);
    if (result.data) {
      this.ref.close(result.data);
      return;
    }
    const status = result.response?.status;
    this.notice.set({
      text:
        status === 409 || status === 422
          ? (detailOf(result.error) ?? 'Die Eingabe passt nicht.')
          : 'Speichern hat nicht geklappt. Ist der Server erreichbar?',
      error: true,
    });
  }
}

/** Heute in der Ortszeit des Browsers (toISOString wäre UTC und nach Mitternacht gestern). */
function today(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}
