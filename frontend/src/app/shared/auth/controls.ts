// Tooltips der Seiten Anmelden, Konto, Mail bestätigen (D1.6) und Nutzerverwaltung (D1.4). Eigene Datei neben
// shared/glossary/controls.ts: Diese Seiten laden nach, ihre Texte gehören nicht ins Start-Bundle
// (Grenze 500 kB). Texte mit {name} sind Funktionen des Benutzernamens.

export type AccountText = string | ((name: string) => string);

/**
 * F29: Regel für Benutzernamen, wortgleich mit der Meldung des Servers (USERNAME_RULE in
 * va_web_api.identity.domain; ein Test im web-api hält beide gleich). Steht unter dem Feld und
 * ist der Fehler am Feld. Geprüft wird klein geschrieben und ohne Rand, wie auf dem Server.
 */
export const USERNAME_RULE =
  '3 bis 32 Zeichen aus a-z, 0-9, Punkt, Unterstrich und Bindestrich, am Anfang ein Buchstabe oder eine Ziffer';
export const USERNAME_PATTERN = /^[a-z0-9][a-z0-9._-]{2,31}$/;

export const ACCOUNT_CONTROLS = {
  'login.submit': 'Meldet dich mit Benutzername und Passwort an.',
  'login.blocked': 'Erst Benutzername und Passwort eingeben.',
  'account.saveName':
    'Speichert den Namen, der oben in der App-Leiste steht. Eine neue Mail-Adresse gilt erst nach dem Link aus der Bestätigungsmail.',
  'account.pending':
    'An diese Adresse ging ein Link. Bis du ihn öffnest (24 Stunden lang), gilt die bisherige.',
  'account.confirmed': 'Du hast die Adresse mit dem Link aus der Bestätigungsmail bestätigt.',
  'account.byAdmin':
    'Ein Admin hat die Adresse beim Anlegen des Kontos eingetragen. Sie gilt damit als bestätigt.',
  'account.export':
    'Lädt alle deine Daten als JSON-Datei herunter: Konto, Profil, Sitzungen und Anmeldungen, ohne Passwörter.',
  'account.changePassword':
    'Ersetzt dein Passwort. Deine anderen Sitzungen enden, diese hier bleibt.',
  'account.changeBlocked':
    'Erst das bisherige Passwort und zweimal dasselbe neue mit mindestens 12 Zeichen eingeben.',
  'account.revokeAll':
    'Beendet alle deine Sitzungen auf allen Geräten, auch diese. Danach meldest du dich neu an.',
  'account.current': 'Mit dieser Sitzung siehst du gerade diese Seite.',
  'account.users': 'Konten anlegen, deaktivieren und Einmal-Passwörter setzen.',
  'account.role':
    'Admins starten Läufe, ändern Profile und verwalten Konten. Nutzer sehen alles an.',
  'sessions.device': 'Browser und Betriebssystem, mit denen die Sitzung angemeldet wurde.',
  'sessions.started': 'Wann die Anmeldung war.',
  'sessions.seen': 'Wann die Sitzung zuletzt etwas abgefragt hat, auf etwa 10 Minuten genau.',
  'sessions.ends':
    'Spätestens dann endet die Sitzung. Nach 12 Stunden ohne Aktivität endet sie schon früher.',
  'sessions.ip': 'Von dieser Adresse im Netz kam die Anmeldung.',
  'sessions.actions': 'Was du mit der Sitzung tun kannst.',
  'sessions.end': 'Beendet diese Sitzung, etwa auf einem fremden oder verlorenen Gerät.',
  'sessions.endCurrent': 'Beendet diese Sitzung hier: Du bist danach abgemeldet.',
  'users.create':
    'Legt das Konto mit einem zufälligen Einmal-Passwort an. Es steht danach einmal auf dieser Seite.',
  'users.createBlocked': 'Erst einen Benutzernamen eingeben.',
  'users.createInvalid': 'Erst einen Benutzernamen nach der Regel unter dem Feld eingeben.',
  'users.roleAdmin': 'Darf Läufe starten, Profile ändern und Konten verwalten.',
  'users.roleUser': 'Darf alles ansehen und die Vorschau nutzen, aber nichts am System ändern.',
  'users.username': 'Name zum Anmelden. Großbuchstaben werden klein geschrieben.',
  'users.displayName': 'Name in der App-Leiste.',
  'users.state': 'Ob sich das Konto anmelden kann.',
  'users.actions': 'Was du mit dem Konto tun kannst.',
  'users.active': 'Das Konto kann sich anmelden.',
  'users.disabled': 'Das Konto kann sich nicht anmelden. Seine Daten bleiben erhalten.',
  'users.mustChange': 'Das Konto hat sein Einmal-Passwort noch nicht durch ein eigenes ersetzt.',
  'users.locked':
    'Nach 5 falschen Passwörtern kann sich das Konto 15 Minuten lang nicht anmelden, von keinem Gerät. Offene Sitzungen bleiben.',
  'users.unlock': (name: string) =>
    `Hebt die Sperre von ${name} auf: ${name} kann sich gleich wieder anmelden. Die Adresse, von der die falschen Passwörter kamen, bleibt bis zum Ende der Frist gesperrt.`,
  'users.disable': (name: string) =>
    `Deaktiviert ${name}. Alle Sitzungen enden; anmelden geht erst nach „Aktivieren“ wieder.`,
  'users.enable': (name: string) => `${name} kann sich wieder anmelden.`,
  'users.reset': (name: string) =>
    `Setzt ein neues Einmal-Passwort für ${name}. Alle Sitzungen von ${name} enden.`,
  'users.own': 'Das eigene Konto änderst du unter „Konto“.',
  'users.copy': 'Kopiert das Einmal-Passwort in die Zwischenablage.',
  'change.unknown': 'Erst muss feststehen, ob dein Konto einen Sicherheitsschlüssel hat.',
  'change.empty': 'Erst dein Passwort eingeben.',
  'change.emptyCode': 'Erst dein Passwort und einen Wiederherstellungscode eingeben.',
  'change.useKey': 'Bestätigt mit dem Sicherheitsschlüssel statt mit einem Code.',
  'change.useCode':
    'Bestätigt mit einem Wiederherstellungscode statt mit dem Schlüssel. Der Code ist danach verbraucht.',
  'confirm.cancel': 'Schließt die Frage, ohne etwas zu ändern.',
  'confirm.account': 'Zu deinem Konto mit der neuen Mail-Adresse.',
  'confirm.login': 'Zur Anmeldung.',
  'confirm.disable': (name: string) => `Deaktiviert ${name} jetzt.`,
  'confirm.enable': (name: string) => `Aktiviert ${name} jetzt.`,
  'confirm.unlock': (name: string) => `Hebt die Sperre von ${name} jetzt auf.`,
  'confirm.create': (name: string) => `Legt ${name} jetzt an.`,
  'confirm.reset': (name: string) => `Setzt das neue Einmal-Passwort für ${name} jetzt.`,
} satisfies Record<string, AccountText>;
