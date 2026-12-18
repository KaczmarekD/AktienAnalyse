import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule } from '@angular/material/dialog';
import { MatTooltipModule } from '@angular/material/tooltip';
import { DomSanitizer } from '@angular/platform-browser';

import { DayTimePipe } from '../shared/format';
import { REPORT_CONTROLS } from './controls';

/** Ein Bericht als Mail: die Vorschau (BER-07) oder einer aus dem Archiv (BER-08). */
export interface DigestView {
  heading: string;
  subject: string;
  period_from: string;
  period_to: string;
  html: string;
}

/**
 * Zeigt einen Depotbericht so, wie die Mail aussieht (D7.6b). Das HTML steht abgeschottet in
 * einem ``iframe`` mit leerem ``sandbox`` wie die Mail im Lauf-Detail: kein Skript, kein
 * Formular, keine Herkunft der App. Gerendert hat es notification mit Autoescape.
 */
@Component({
  selector: 'app-digest-view-dialog',
  imports: [DayTimePipe, MatButtonModule, MatDialogModule, MatTooltipModule],
  template: `
    <h2 mat-dialog-title>{{ data.heading }}</h2>
    <mat-dialog-content>
      <p class="meta" data-meta>
        {{ data.subject }} · {{ data.period_from | dayTime }} bis {{ data.period_to | dayTime }}
      </p>
      <iframe class="mail-frame" sandbox="" [title]="data.heading" [attr.srcdoc]="html"></iframe>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button
        matButton="filled"
        type="button"
        [mat-dialog-close]="undefined"
        data-action="close"
        [matTooltip]="controls.close"
      >
        Schließen
      </button>
    </mat-dialog-actions>
  `,
  // Die Mail ist so hoch wie im Lauf-Detail (`.mail-frame`, 70 % der Fensterhöhe, F33 der
  // UI-Sichtung 12/2026). Dafür darf der Inhalt des Dialogs höher sein als die üblichen 65vh: 80vh
  // lassen Platz für die Metazeile, Maß nur dieses Dialogs. Auf einem kleinen Fenster schrumpft
  // die Mail, statt den Inhalt scrollen zu lassen: Ein scrollbarer Inhalt ohne Element mit Fokus
  // ist für die Tastatur nicht erreichbar (axe scrollable-region-focusable). Scrollen kann das
  // iframe selbst, es ist fokussierbar.
  styles: `
    mat-dialog-content {
      display: flex;
      flex-direction: column;
      max-height: 80vh;
    }
    .meta {
      flex: none;
      margin: 0 0 var(--va-space-sm);
    }
    .mail-frame {
      flex: 0 1 auto;
      min-height: 0;
    }
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DigestViewDialog {
  protected readonly data = inject<DigestView>(MAT_DIALOG_DATA);
  protected readonly controls = REPORT_CONTROLS;
  // Vertrauenswürdig nur im abgeschotteten iframe: sandbox="" lässt kein Skript laufen.
  protected readonly html = inject(DomSanitizer).bypassSecurityTrustHtml(this.data.html);
}
