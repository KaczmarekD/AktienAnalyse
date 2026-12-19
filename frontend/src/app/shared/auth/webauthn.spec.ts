// Sicherheitsschlüssel im Browser (D11): Umwandlung durch den Browser, seine Fehler als Text.
// navigator.credentials ist nachgebildet, jsdom kennt es nicht.
import { vi } from 'vitest';

import { browserKey, KEY_ABORTED, KEY_FAILED, KEY_UNSUPPORTED, keyError } from './webauthn';

const OPTIONS = { challenge: 'AAAA', rpId: 'localhost' };
const ANSWER = { id: 'AAAA', type: 'public-key' };

function named(name: string): Error {
  return Object.assign(new Error('x'), { name });
}

function browser(get: (options: unknown) => Promise<unknown>, secure = true): void {
  vi.stubGlobal('isSecureContext', secure);
  vi.stubGlobal('PublicKeyCredential', {
    parseRequestOptionsFromJSON: (options: object) => ({ ...options, parsed: true }),
  });
  vi.stubGlobal('navigator', { credentials: { get } });
}

describe('browserKey', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('lets the browser convert options and answer', async () => {
    const asked: unknown[] = [];
    browser((options) => {
      asked.push(options);
      return Promise.resolve({ toJSON: () => ANSWER });
    });
    const { signal } = new AbortController();
    expect(await browserKey.get(OPTIONS, signal)).toEqual(ANSWER);
    expect(asked).toEqual([{ publicKey: { ...OPTIONS, parsed: true }, signal }]);
  });

  it('needs a secure context', async () => {
    browser(() => Promise.resolve(null), false);
    await expect(browserKey.get(OPTIONS)).rejects.toThrow(KEY_UNSUPPORTED);
  });

  it('needs a browser with WebAuthn', async () => {
    browser(() => Promise.resolve(null));
    vi.stubGlobal('PublicKeyCredential', undefined);
    await expect(browserKey.get(OPTIONS)).rejects.toThrow(KEY_UNSUPPORTED);
  });

  it('says what went wrong', async () => {
    browser(() => Promise.reject(named('NotAllowedError')));
    await expect(browserKey.get(OPTIONS)).rejects.toThrow(KEY_ABORTED);
    browser(() => Promise.resolve(null));
    await expect(browserKey.get(OPTIONS)).rejects.toThrow(KEY_FAILED);
  });

  it('maps the errors of the browser', () => {
    expect(keyError(named('NotAllowedError')).message).toBe(KEY_ABORTED);
    expect(keyError(named('AbortError')).message).toBe(KEY_ABORTED);
    expect(keyError(named('SecurityError')).message).toBe(KEY_UNSUPPORTED);
    expect(keyError(named('TypeError')).message).toBe(KEY_FAILED);
    expect(keyError('x').message).toBe(KEY_FAILED);
  });
});
