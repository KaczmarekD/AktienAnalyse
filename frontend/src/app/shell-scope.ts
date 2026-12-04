import { Dialog } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { MAT_TOOLTIP_DEFAULT_OPTIONS, MatTooltipDefaultOptions } from '@angular/material/tooltip';

// Tooltips (Spec, Tooltips und Begriffe): erscheinen bei Hover, Fokus und langem Drücken
export const TOOLTIP_DEFAULTS: MatTooltipDefaultOptions = {
  showDelay: 400,
  hideDelay: 0,
  touchendHideDelay: 2500,
  position: 'above',
};

/**
 * Voreinstellungen für alles unter der App-Hülle (G9): Tooltips und die Dialoge, die eine Ansicht
 * öffnet. Lädt mit der App-Leiste nach dem Start. In `app.config.ts` holte schon der Token des
 * Tooltips Tooltip, Overlay und A11y ins Start-Bundle (rund 100 kB).
 *
 * `MatDialog` und `Dialog` stehen hier, damit Dialoge an der Hülle hängen statt an der Wurzel:
 * Ein Dialog erbt die Voreinstellungen von dem Injector, an dem der Dialog-Dienst hängt. Ein Dienst
 * in `root` öffnet deshalb keine Dialoge.
 */
@Component({
  selector: 'app-shell-scope',
  template: '<ng-content />',
  styles: ':host { display: contents; }',
  providers: [
    { provide: MAT_TOOLTIP_DEFAULT_OPTIONS, useValue: TOOLTIP_DEFAULTS },
    Dialog,
    MatDialog,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ShellScope {}
