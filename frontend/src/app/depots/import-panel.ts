import {
  ChangeDetectionStrategy,
  Component,
  computed,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatTooltipModule } from '@angular/material/tooltip';

import { bankSourcesResource } from '../api/@angular/common.gen';
import { importHoldings, previewImport } from '../api/sdk.gen';
import type {
  BankSource,
  Holdings,
  ImportEntry,
  ImportFile,
  ImportPreview,
} from '../api/types.gen';
import { DayPipe, DecPipe } from '../shared/format';
import { CONTROLS } from '../shared/glossary/controls';
import { ENTRIES, termTip } from '../shared/glossary/glossary';
import { loaded } from '../shared/resource';
import { FORM_FIELD_DEFAULTS } from '../shared/ui/form-field';
import { AppIcon } from '../shared/ui/icon';
import { Notice, NoticeBox } from '../shared/ui/notice';
import { AppSection } from '../shared/ui/section';
import { Term } from '../shared/ui/term';
import {
  DEPOT_CONTROLS,
  detailOf,
  FILE_FORMATS,
  IMPORT_STATUS,
  IMPORT_TEXT,
  OWN_FORMAT,
} from './controls';

/** So nennt das web-api den Dienst in der 503, wenn depot-gateway fehlt (`BankUnavailable`). */
const GATEWAY = 'depot-gateway';

/** Wie portfolio (D3.5): höchstens 640 KiB. */
export const MAX_FILE_BYTES = 640 * 1024;

/** Inhalt einer Datei als Base64, ohne den Kopf einer data:-URL. */
export async function fileBase64(file: Blob): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  const chunk = 0x8000;
  for (let start = 0; start < bytes.length; start += chunk) {
    binary += String.fromCharCode(...bytes.subarray(start, start + chunk));
  }
  return btoa(binary);
}

/** Text zu einem fremden Format: wo die Datei herkommt und was übernommen wird (BANK-02). */
export function formatText(source: BankSource): string {
  const origin = FILE_FORMATS[source.id] ?? `Datei im Format „${source.name}“.`;
  const taken = source.capabilities.includes('cost_basis')
    ? IMPORT_TEXT.withCost
    : IMPORT_TEXT.withoutCost;
  return `${origin} ${taken}`;
}

/**
 * Datei (D3.6, DEP-05; seit D8.5 auch fremde Formate, BANK-09): Download der Positionen als CSV
 * im eigenen Format und Import mit Abgleich. Das Format wählt man vor der Datei: das eigene oder
 * ein Datei-Adapter von depot-gateway (`GET /bank/sources`); ist er nicht erreichbar, bleibt das
 * eigene. Eine Beobachtungsliste übernimmt keinen Bestand, sie hat nur das eigene Format. Eine
 * gewählte Datei zeigt je ISIN neu, geändert, gleich oder entfällt, die Zeilen, die nicht erkannt
 * wurden, und bei fremden Formaten Stand und Anmerkungen der Quelle. „Übernehmen“ geht nur ohne
 * abgelehnte Zeilen, mit `If-Match` auf den Depotstand des Abgleichs und demselben Format.
 */
@Component({
  selector: 'app-import-panel',
  imports: [
    AppIcon,
    AppSection,
    DayPipe,
    DecPipe,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatTooltipModule,
    NoticeBox,
    Term,
  ],
  // Felder mit Rand wie in der Designvorlage; ohne sind die Beschriftungen zu kontrastarm (axe)
  providers: [FORM_FIELD_DEFAULTS],
  template: `
    <app-section heading="Datei" data-import>
      @if (foreign()) {
        <mat-form-field class="format">
          <mat-label>Format</mat-label>
          <!-- natives select wie bei den News: mat-select zöge Overlay und A11y nach. Die Wahl
               steht an den Optionen: Sie kommen erst mit der Antwort von depot-gateway. -->
          <select
            matNativeControl
            data-field="format"
            [disabled]="busy()"
            [matTooltip]="formatTip"
            (change)="selectFormat($event)"
          >
            <option value="" [selected]="!selected()">{{ ownFormat }}</option>
            @for (source of fileSources(); track source.id) {
              <option [value]="source.id" [selected]="source.id === selected()?.id">
                {{ source.name }}
              </option>
            }
          </select>
        </mat-form-field>
      }
      <p class="hint" data-format-hint>
        @if (selected(); as source) {
          {{ describe(source) }}
        } @else if (watchlist()) {
          <!-- F24: eine Beobachtungsliste hat weder Mengen noch Einstand noch Kasse -->
          Eigenes Format: <code>isin;menge;einstand;notiz</code> mit leerer Menge und leerem
          Einstand, mit Kopfzeile auch nur <code>isin;notiz</code>. Trennzeichen Semikolon.
        } @else {
          <!-- F25: wie der Download, mit der optionalen Spalte einheit -->
          Eigenes Format: <code>isin;menge;einstand;notiz</code>, optional
          <code>einheit</code> (<code>stueck</code> oder <code>nennwert</code>). Trennzeichen
          Semikolon, Dezimalkomma. Die Kasse steht nicht in der Datei.
        }
      </p>
      @if (sourcesUnavailable()) {
        <p class="hint" data-sources-unavailable>{{ texts.sourcesUnavailable }}</p>
      }
      <div class="cluster">
        <a
          matButton="outlined"
          data-action="csv"
          download
          [href]="csvUrl()"
          [matTooltip]="controls.csv"
          ><app-icon name="download" />Als CSV herunterladen</a
        >
        @if (!readonly()) {
          <button
            matButton="outlined"
            type="button"
            data-action="choose"
            disabledInteractive
            [disabled]="busy()"
            [matTooltip]="busy() ? busyTip : controls.chooseFile"
            (click)="pick(picker)"
          >
            <app-icon name="upload" />
            Datei wählen
          </button>
          <input
            #picker
            class="picker"
            type="file"
            accept=".csv,text/csv,text/plain"
            data-field="file"
            (change)="choose($event)"
          />
        }
      </div>

      @if (preview(); as preview) {
        <p class="meta" data-summary>
          {{ filename() }}: {{ count('new') }} neu, {{ count('changed') }} geändert,
          {{ count('unchanged') }} gleich, {{ count('removed') }} entfällt,
          {{ preview.rejected.length }} nicht erkannt
        </p>
        @if (preview.as_of) {
          <p class="meta" data-as-of><app-term key="file_as_of" />: {{ preview.as_of | day }}</p>
        }
        @if (preview.warnings.length > 0) {
          <p class="meta">{{ texts.warnings }}</p>
          <ul class="divided-list warnings" data-warnings>
            @for (warning of preview.warnings; track $index) {
              <li>{{ warning }}</li>
            }
          </ul>
        }
        @if (preview.rejected.length > 0) {
          <ul class="divided-list rejected" data-rejected>
            @for (row of preview.rejected; track row.line) {
              <li>Zeile {{ row.line }}: {{ row.reason }}</li>
            }
          </ul>
        }
        @if (preview.entries.length > 0) {
          <table class="data-table" data-entries>
            <thead>
              <tr>
                <th scope="col"><app-term key="security" /></th>
                <th scope="col"><span tabindex="0" [matTooltip]="statusTip">Abgleich</span></th>
                <th scope="col" class="num">
                  <span tabindex="0" [matTooltip]="beforeTip">vorher</span>
                </th>
                <th scope="col" class="num">
                  <span tabindex="0" [matTooltip]="afterTip">nachher</span>
                </th>
              </tr>
            </thead>
            <tbody>
              @for (entry of preview.entries; track entry.isin) {
                <tr [attr.data-entry]="entry.isin" [attr.data-status]="entry.status">
                  <td>
                    <!-- F27: derselbe Name wie bei den Positionen -->
                    @if (entry.name) {
                      <span class="name">{{ entry.name }}</span>
                    }
                    <span [class.hint]="entry.name">{{ entry.isin }}</span>
                    @if (entry.pending) {
                      <span class="badge badge--muted" tabindex="0" [matTooltip]="pendingTip"
                        >wird geprüft</span
                      >
                    }
                  </td>
                  <td>
                    <span class="badge" tabindex="0" [matTooltip]="statuses[entry.status].tip">{{
                      statuses[entry.status].label
                    }}</span>
                  </td>
                  <td class="num">{{ entry.before?.quantity | dec }}</td>
                  <td class="num">{{ entry.after?.quantity | dec }}</td>
                </tr>
              }
            </tbody>
          </table>
        }
        <div class="cluster actions">
          <button
            matButton="filled"
            type="button"
            data-action="apply"
            disabledInteractive
            [disabled]="busy() || preview.rejected.length > 0"
            [matTooltip]="
              preview.rejected.length > 0
                ? controls.applyBlocked
                : busy()
                  ? busyTip
                  : watchlist()
                    ? controls.applyWatchlist
                    : controls.apply
            "
            (click)="apply()"
          >
            {{ busy() ? 'Übernimmt …' : 'Übernehmen' }}
          </button>
          <button
            matButton
            type="button"
            data-action="cancel-import"
            disabledInteractive
            [disabled]="busy()"
            [matTooltip]="busy() ? busyTip : controls.cancelImport"
            (click)="discard()"
          >
            Verwerfen
          </button>
        </div>
      }
      <app-notice [notice]="notice()" />
    </app-section>
  `,
  styles: `
    .picker {
      display: none;
    }

    .name {
      display: block;
    }

    .rejected,
    .warnings {
      margin: var(--va-space-sm) 0;
    }

    .actions {
      margin-top: var(--va-space-md);
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ImportPanel {
  readonly depotId = input.required<number>();
  /** Archiviert: nur der Download */
  readonly readonly = input(false);
  /** Beobachtungsliste: nur das eigene Format, portfolio lehnt einen Bestand aus der Quelle ab */
  readonly watchlist = input(false);
  readonly imported = output<Holdings>();

  protected readonly controls = DEPOT_CONTROLS;
  protected readonly texts = IMPORT_TEXT;
  protected readonly busyTip = CONTROLS.busy;
  protected readonly ownFormat = OWN_FORMAT;
  protected readonly formatTip = termTip(ENTRIES.file_format);
  protected readonly describe = formatText;
  protected readonly statuses = IMPORT_STATUS;
  protected readonly statusTip = 'Was die Datei mit der Position macht.';
  protected readonly beforeTip = 'Menge im aktuellen Depotstand.';
  protected readonly afterTip = 'Menge laut Datei.';
  protected readonly pendingTip = termTip(ENTRIES.pending);

  protected readonly csvUrl = computed(() => `/api/v1/depots/${this.depotId()}/holdings/csv`);
  protected readonly preview = signal<ImportPreview | undefined>(undefined);
  protected readonly filename = signal('');
  protected readonly busy = signal(false);
  protected readonly notice = signal<Notice | undefined>(undefined);
  /** Fremde Formate: nicht für archivierte Depots (kein Import) und Beobachtungslisten. */
  protected readonly foreign = computed(() => !this.readonly() && !this.watchlist());
  /**
   * ID des Datei-Adapters, leer für das eigene Format. Archivieren und Wiederherstellen setzt
   * sie zurück, sonst stünde nach dem Wiederherstellen ein altes Format ohne Anzeige.
   */
  protected readonly format = linkedSignal({ source: this.foreign, computation: () => '' });

  /** Ohne fremde Formate fragt die Ansicht depot-gateway nicht. */
  private readonly sources = bankSourcesResource(() => (this.foreign() ? {} : undefined));
  /** Nur Dateien, die einen Bestand liefern; Banken kommen mit D9 über einen eigenen Weg. */
  protected readonly fileSources = computed(() =>
    (loaded(this.sources) ?? []).filter(
      (source) => source.kind === 'file' && source.capabilities.includes('holdings'),
    ),
  );
  protected readonly selected = computed(() =>
    this.fileSources().find((source) => source.id === this.format()),
  );
  protected readonly sourcesUnavailable = computed(
    () => this.foreign() && this.sources.error() !== undefined,
  );
  private content = '';
  /** Format des Abgleichs: „Übernehmen“ schickt dieselbe Datei im selben Format. */
  private source: string | undefined;

  private body(): ImportFile {
    const body: ImportFile = { filename: this.filename(), content_base64: this.content };
    if (this.source) {
      body.source = this.source;
    }
    return body;
  }

  protected selectFormat(event: Event): void {
    this.reset();
    this.format.set((event.target as HTMLSelectElement).value);
  }

  /**
   * Meldung zu einem Fehler beim Lesen in fremdem Format, der nicht an der Datei liegt. 503 gibt
   * es auch ohne portfolio oder Datenbank, dann geht das eigene Format ebenso wenig: Nur wenn das
   * web-api depot-gateway nennt, gilt der Hinweis auf das eigene Format.
   */
  private gatewayError(
    source: string | undefined,
    status: number | undefined,
    error: unknown,
  ): string | undefined {
    if (!source) {
      return undefined;
    }
    if (status === 502) {
      return IMPORT_TEXT.adapterFailed;
    }
    return status === 503 && detailOf(error)?.startsWith(GATEWAY)
      ? IMPORT_TEXT.gatewayUnavailable
      : undefined;
  }

  protected count(status: ImportEntry['status']): number {
    return this.preview()?.entries.filter((entry) => entry.status === status).length ?? 0;
  }

  protected async choose(event: Event): Promise<void> {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    input.value = ''; // dieselbe Datei nach einer Korrektur noch einmal wählen
    if (!file) {
      return;
    }
    this.reset();
    if (file.size > MAX_FILE_BYTES) {
      this.notice.set({ text: 'Die Datei ist größer als 640 KiB.', error: true });
      return;
    }
    this.busy.set(true);
    this.content = await fileBase64(file);
    this.filename.set(file.name);
    // Nur ein angebotenes Format: Ohne Antwort von depot-gateway ist es das eigene
    const source = this.selected()?.id;
    this.source = source;
    const result = await previewImport({
      path: { depot_id: this.depotId() },
      body: this.body(),
    });
    this.busy.set(false);
    if (result.data) {
      this.preview.set(result.data);
      return;
    }
    const status = result.response?.status;
    this.notice.set({
      text:
        status === 422 || status === 413 || status === 409
          ? (detailOf(result.error) ?? 'Die Datei ist nicht lesbar.')
          : (this.gatewayError(source, status, result.error) ??
            'Die Datei ließ sich nicht prüfen. Ist der Server erreichbar?'),
      error: true,
    });
  }

  protected async apply(): Promise<void> {
    const preview = this.preview();
    if (!preview || preview.rejected.length > 0 || this.busy()) {
      return;
    }
    this.busy.set(true);
    const source = this.source;
    const result = await importHoldings({
      path: { depot_id: this.depotId() },
      body: this.body(),
      headers: { 'if-match': `"${preview.base_version}"` },
    });
    this.busy.set(false);
    if (result.data) {
      const version = result.data.version;
      this.reset();
      this.notice.set({ text: `Datei übernommen: Depotstand ${version}.` });
      this.imported.emit(result.data);
      return;
    }
    const status = result.response?.status;
    this.notice.set({
      text:
        status === 409
          ? 'Der Depotstand hat sich inzwischen geändert. Wähle die Datei noch einmal, um neu abzugleichen.'
          : status === 422
            ? (detailOf(result.error) ?? 'Die Datei passt nicht.')
            : (this.gatewayError(source, status, result.error) ??
              'Übernehmen hat nicht geklappt. Ist der Server erreichbar?'),
      error: true,
    });
  }

  /** Gesperrt mit disabledInteractive: Der Klick kommt an, öffnet aber nichts. */
  protected pick(picker: HTMLInputElement): void {
    if (!this.busy()) {
      picker.click();
    }
  }

  protected discard(): void {
    if (!this.busy()) {
      this.reset();
    }
  }

  protected reset(): void {
    this.preview.set(undefined);
    this.filename.set('');
    this.notice.set(undefined);
    this.content = '';
    this.source = undefined;
  }
}
