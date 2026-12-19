import { ChangeDetectionStrategy, Component, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatDialog } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatRadioModule } from '@angular/material/radio';
import { MatTooltipModule } from '@angular/material/tooltip';
import { firstValueFrom } from 'rxjs';

import { listUsersResource } from '../api/@angular/common.gen';
import { createUser, disableUser, enableUser, resetPassword, unlockUser } from '../api/sdk.gen';
import type { Account } from '../api/types.gen';
import { AuthStore } from '../shared/auth/auth.store';
import { ACCOUNT_CONTROLS, USERNAME_PATTERN, USERNAME_RULE } from '../shared/auth/controls';
import { oneTimePassword } from '../shared/auth/one-time-password';
import { DayTimePipe } from '../shared/format';
import { keptValue, loadError } from '../shared/resource';
import { FORM_FIELD_DEFAULTS, inputValue } from '../shared/ui/form-field';
import { AppIcon } from '../shared/ui/icon';
import { Notice, NoticeBox } from '../shared/ui/notice';
import { PageHeader } from '../shared/ui/page-header';
import { AppSection } from '../shared/ui/section';
import { AppState } from '../shared/ui/state';
import { ChangeData, ChangeDialog, ChangeResult, detail } from './change-dialog';

type Role = Account['role'];

/**
 * Nutzerverwaltung (/admin/users, D1.4, nur Admins): Konten ansehen, anlegen, deaktivieren,
 * aktivieren und ein Einmal-Passwort setzen. Das Einmal-Passwort entsteht im Browser
 * (one-time-password.ts) und steht einmal auf der Seite, zum Weitergeben; der Server schickt nie
 * eins zurück. Am eigenen Konto ändert ein Admin hier nichts (dafür gibt es „Konto“).
 *
 * Seit D11.3 bestätigt der Admin jede Änderung mit Passwort und zweitem Faktor (MFA-16): Der
 * ChangeDialog fragt beides ab und schickt die Änderung ab, die Seite zeigt das Ergebnis.
 *
 * Seit F29 prüft die Seite den Benutzernamen selbst, mit demselben Regeltext wie der Server, und
 * zeigt Fehler am Feld. Seit S04 steht in der Liste, bis wann ein Konto nach Fehlversuchen
 * gesperrt ist, und „Sperre aufheben“ (auch am eigenen Konto). Seit F30 behalten die Spalten
 * ihre Breite, wenn sich Status oder Aktionen ändern.
 */
@Component({
  selector: 'app-users-page',
  imports: [
    AppIcon,
    AppSection,
    AppState,
    DayTimePipe,
    MatButtonModule,
    MatFormFieldModule,
    MatInputModule,
    MatRadioModule,
    MatTooltipModule,
    NoticeBox,
    PageHeader,
  ],
  providers: [FORM_FIELD_DEFAULTS],
  templateUrl: './users-page.html',
  styleUrl: './users-page.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class UsersPage {
  private readonly auth = inject(AuthStore);
  private readonly dialog = inject(MatDialog);
  protected readonly controls = ACCOUNT_CONTROLS;
  protected readonly value = inputValue;

  private readonly resource = listUsersResource(() => ({}));
  protected readonly users = keptValue(() => this.resource);
  protected readonly error = computed(() => loadError(this.resource, 'Keine Konten gefunden.'));

  protected readonly usernameRule = USERNAME_RULE;
  protected readonly username = signal('');
  protected readonly displayName = signal('');
  protected readonly email = signal('');
  protected readonly role = signal<Role>('user');
  /** Das Feld wurde verlassen oder „Konto anlegen“ geklickt: ab dann steht ein Fehler dort. */
  protected readonly usernameTouched = signal(false);
  /** Was der Server zum Namen sagte (400 mit der Regel, 409 schon vergeben). */
  private readonly usernameRefused = signal<string | undefined>(undefined);
  private readonly usernameValid = computed(() =>
    USERNAME_PATTERN.test(this.username().trim().toLowerCase()),
  );
  protected readonly usernameError = computed(() => {
    const refused = this.usernameRefused();
    if (refused) {
      return refused;
    }
    const filled = this.username().trim() !== '';
    return this.usernameTouched() && filled && !this.usernameValid() ? USERNAME_RULE : undefined;
  });
  protected readonly canCreate = computed(() => this.usernameValid());
  protected readonly createBlocked = computed(() =>
    this.username().trim() === ''
      ? this.controls['users.createBlocked']
      : this.controls['users.createInvalid'],
  );

  protected readonly notice = signal<Notice | undefined>(undefined);
  /** Das Einmal-Passwort der letzten Aktion; es steht nur hier, bis zur nächsten Aktion. */
  protected readonly oneTime = signal<{ username: string; password: string } | undefined>(
    undefined,
  );

  protected isSelf(account: Account): boolean {
    return account.id === this.auth.user()?.id;
  }

  protected setUsername(event: Event): void {
    this.username.set(this.value(event));
    this.usernameRefused.set(undefined);
  }

  protected async create(): Promise<void> {
    // disabledInteractive: Der Button bleibt fokussierbar, ein Klick zeigt nur den Grund am Feld
    this.usernameTouched.set(true);
    if (!this.canCreate()) {
      return;
    }
    const name = this.username().trim().toLowerCase();
    const password = oneTimePassword();
    const result = await this.change({
      title: 'Konto anlegen?',
      text: `${name} bekommt ein Einmal-Passwort und die Rolle ${this.role() === 'admin' ? 'Admin' : 'Nutzer'}.`,
      confirm: 'Anlegen',
      confirmTip: this.controls['confirm.create'](name),
      run: (confirmation) =>
        createUser({
          body: {
            username: name,
            role: this.role(),
            display_name: this.displayName().trim() || null,
            email: this.email().trim() || null,
            one_time_password: password,
            confirmation,
          },
        }),
    });
    if (!result) {
      return;
    }
    if (!result.data) {
      const text = detail(result.error, 'Das Konto konnte nicht angelegt werden.');
      const status = result.response?.status;
      if (status === 409 || (status === 400 && text === USERNAME_RULE)) {
        this.usernameRefused.set(text); // am Feld, nicht oben auf der Seite
      } else {
        this.notice.set({ text, error: true });
      }
      return;
    }
    this.oneTime.set({ username: name, password });
    this.notice.set({ text: `Konto ${name} angelegt.` });
    this.usernameTouched.set(false);
    this.username.set('');
    this.displayName.set('');
    this.email.set('');
    this.role.set('user');
    this.resource.reload();
  }

  protected async disable(account: Account): Promise<void> {
    if (this.isSelf(account)) {
      return;
    }
    const name = account.username;
    const result = await this.change({
      title: 'Konto deaktivieren?',
      text: `${name} kann sich danach nicht mehr anmelden, alle Sitzungen enden. „Aktivieren“ macht das rückgängig.`,
      confirm: 'Deaktivieren',
      confirmTip: this.controls['confirm.disable'](name),
      run: (confirmation) => disableUser({ path: { user_id: account.id }, body: { confirmation } }),
    });
    this.finish(result, `${name} ist deaktiviert. Alle Sitzungen sind beendet.`);
  }

  protected async enable(account: Account): Promise<void> {
    const name = account.username;
    const result = await this.change({
      title: 'Konto aktivieren?',
      text: `${name} kann sich danach wieder anmelden.`,
      confirm: 'Aktivieren',
      confirmTip: this.controls['confirm.enable'](name),
      run: (confirmation) => enableUser({ path: { user_id: account.id }, body: { confirmation } }),
    });
    this.finish(result, `${name} ist wieder aktiv.`);
  }

  protected async reset(account: Account): Promise<void> {
    if (this.isSelf(account)) {
      return;
    }
    const name = account.username;
    const password = oneTimePassword();
    const result = await this.change({
      title: 'Einmal-Passwort setzen?',
      text: `${name} meldet sich danach mit einem neuen Einmal-Passwort an und ersetzt es gleich. Alle Sitzungen von ${name} enden.`,
      confirm: 'Setzen',
      confirmTip: this.controls['confirm.reset'](name),
      run: (confirmation) =>
        resetPassword({
          path: { user_id: account.id },
          body: { one_time_password: password, confirmation },
        }),
    });
    if (
      this.finish(
        result,
        `Neues Einmal-Passwort für ${name} gesetzt. Alle Sitzungen von ${name} sind beendet.`,
      )
    ) {
      this.oneTime.set({ username: name, password });
    }
  }

  /** S04: Sperre nach Fehlversuchen aufheben, auch am eigenen Konto. */
  protected async unlock(account: Account): Promise<void> {
    const name = account.username;
    const result = await this.change({
      title: 'Sperre aufheben?',
      text: `${name} kann sich danach gleich wieder anmelden, auch vor dem Ende der Sperre.`,
      confirm: 'Aufheben',
      confirmTip: this.controls['confirm.unlock'](name),
      run: (confirmation) => unlockUser({ path: { user_id: account.id }, body: { confirmation } }),
    });
    this.finish(result, `Die Sperre von ${name} ist aufgehoben.`);
  }

  protected copy(password: string): void {
    const done = navigator.clipboard?.writeText(password) ?? Promise.reject(new Error('ohne'));
    done.then(
      () => this.notice.set({ text: 'Einmal-Passwort kopiert.' }),
      // Ohne Erlaubnis oder ohne Fokus lehnt der Browser ab: kein Fehler in der Konsole
      () =>
        this.notice.set({
          text: 'Kopieren ging nicht. Bitte das Einmal-Passwort von Hand abschreiben.',
          error: true,
        }),
    );
  }

  /** Nach Deaktivieren, Aktivieren, Zurücksetzen: 204 heißt erledigt (ohne Inhalt). */
  private finish(result: ChangeResult | undefined, done: string): boolean {
    if (!result) {
      return false; // abgebrochen
    }
    if (result.response?.status !== 204) {
      this.notice.set({ text: detail(result.error, 'Das hat nicht geklappt.'), error: true });
      return false;
    }
    this.notice.set({ text: done });
    this.resource.reload();
    return true;
  }

  /** Fragt nach Passwort und zweitem Faktor und schickt die Änderung ab; ohne Wert: abgebrochen. */
  private async change(data: Omit<ChangeData, 'cancelTip'>): Promise<ChangeResult | undefined> {
    const ref = this.dialog.open<ChangeDialog, ChangeData, ChangeResult>(ChangeDialog, {
      data: { ...data, cancelTip: this.controls['confirm.cancel'] },
      width: '28rem',
      maxWidth: '100%',
    });
    const result = await firstValueFrom(ref.afterClosed());
    if (result) {
      // Erst nach der Antwort: „Abbrechen“ nimmt dem Admin das letzte Einmal-Passwort nicht weg
      this.notice.set(undefined);
      this.oneTime.set(undefined);
    }
    return result;
  }
}
