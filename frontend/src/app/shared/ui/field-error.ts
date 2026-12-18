import { Directive, effect, inject, input, signal } from '@angular/core';
import { MatInput } from '@angular/material/input';

/**
 * Fehlerzustand eines Felds mit eigenem Signal statt Angular Forms (F12, F19): `appFieldError`
 * bekommt den Text des Fehlers, ohne Fehler nichts. Das Formularfeld zeigt dann den Rahmen in
 * Fehlerfarbe und sein `mat-error`, verknüpft über `aria-describedby` und angesagt über die
 * Live-Region des Felds; `aria-invalid` setzt `matInput` selbst (bei einem leeren Pflichtfeld
 * nicht, dort sagt `aria-required` genug). Wann ein Fehler sichtbar wird, entscheidet die
 * Ansicht, in der Regel erst nach Berührung (`TouchedFields`).
 */
@Directive({ selector: '[matInput][appFieldError], [matNativeControl][appFieldError]' })
export class FieldError {
  readonly appFieldError = input<string | null | undefined>();
  private readonly control = inject(MatInput);

  constructor() {
    // matInput rechnet seinen Fehlerzustand nur mit einem Control von Angular Forms nach
    effect(() => {
      const invalid = !!this.appFieldError();
      if (this.control.errorState !== invalid) {
        this.control.errorState = invalid;
        this.control.stateChanges.next();
      }
    });
  }
}

/**
 * Welche Felder jemand berührt hat, je Schlüssel: verlassen (`blur`) oder speichern wollen. Ein
 * Feldfehler erscheint erst danach, ein Feld, das später dazukommt, ist unberührt (F19).
 */
export class TouchedFields {
  private readonly keys = signal<ReadonlySet<string>>(new Set());

  has(key: string): boolean {
    return this.keys().has(key);
  }

  touch(...keys: string[]): void {
    if (keys.every((key) => this.keys().has(key))) {
      return;
    }
    this.keys.update((touched) => new Set([...touched, ...keys]));
  }

  reset(): void {
    this.keys.set(new Set());
  }
}
