// Sicherheitsschlüssel im Browser (D11, ADR-0015): die einzige Stelle, die navigator.credentials
// anfasst. Optionen und Antwort gehen als JSON nach WebAuthn Level 3 vom und zum web-api; die
// Umwandlung macht der Browser selbst (parseRequestOptionsFromJSON, toJSON).
import { InjectionToken } from '@angular/core';

import type {
  AuthenticationResponseJson,
  PublicKeyCredentialRequestOptionsJson,
} from '../../api/types.gen';

export const KEY_UNSUPPORTED =
  'Hier geht kein Sicherheitsschlüssel: Der Browser bietet ihn nur über https:// und den Namen des UI an.';
export const KEY_ABORTED =
  'Abgebrochen, oder die Zeit ist abgelaufen. Bitte erneut versuchen, den Schlüssel einstecken und berühren.';
export const KEY_FAILED = 'Der Browser konnte den Sicherheitsschlüssel nicht abfragen.';

/** Der Schlüssel hat nicht geantwortet; ``message`` steht so im UI. */
export class KeyError extends Error {}

export interface SecurityKey {
  /** Fragt den Schlüssel (``navigator.credentials.get``). Wirft ``KeyError``. */
  get(
    options: PublicKeyCredentialRequestOptionsJson,
    signal?: AbortSignal,
  ): Promise<AuthenticationResponseJson>;
}

/** Fehler des Browsers als Text: abgebrochen, falsche Adresse oder etwas anderes. */
export function keyError(error: unknown): KeyError {
  const name = error instanceof Error ? error.name : '';
  if (name === 'NotAllowedError' || name === 'AbortError' || name === 'TimeoutError') {
    return new KeyError(KEY_ABORTED);
  }
  return new KeyError(name === 'SecurityError' ? KEY_UNSUPPORTED : KEY_FAILED);
}

export const browserKey: SecurityKey = {
  async get(options, signal) {
    const api = globalThis.PublicKeyCredential;
    if (!globalThis.isSecureContext || !api?.parseRequestOptionsFromJSON) {
      throw new KeyError(KEY_UNSUPPORTED);
    }
    try {
      const publicKey = api.parseRequestOptionsFromJSON(
        options as unknown as PublicKeyCredentialRequestOptionsJSON,
      );
      const credential = await navigator.credentials.get({ publicKey, signal });
      if (!credential) {
        throw new KeyError(KEY_FAILED);
      }
      return (credential as PublicKeyCredential).toJSON() as AuthenticationResponseJson;
    } catch (error) {
      throw error instanceof KeyError ? error : keyError(error);
    }
  },
};

/** Tests setzen hier einen nachgebildeten Schlüssel ein. */
export const SECURITY_KEY = new InjectionToken<SecurityKey>('SECURITY_KEY', {
  providedIn: 'root',
  factory: () => browserKey,
});
