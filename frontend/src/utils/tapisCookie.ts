import { parseJwt } from './jwt';

/**
 * Embedded (Tapis UI) authentication.
 *
 * When the portal is framed inside Tapis UI, the host delivers the user's
 * Tapis access token as a cookie. If a usable token is present there, it is
 * used directly and the manual login screen is skipped. When the portal is
 * opened on its own, no such cookie exists and the normal login flow applies.
 *
 * Cookies are checked in order, and the first valid, unexpired token wins:
 *   1. X-Tapis-Token: the bare JWT, delivered by Tapis UI when it frames the portal.
 *   2. tapis-token: Tapis UI's own session cookie (seen in local setups), a
 *      URL-encoded JSON object: {"access_token":"<jwt>","expires_at":"...","expires_in":14400}.
 *
 * The cookie names can be overridden at build time with
 * VITE_TAPIS_TOKEN_COOKIE (comma-separated list of names, checked in order).
 */
const DEFAULT_COOKIE_NAMES = ['X-Tapis-Token', 'x-tapis-token', 'tapis-token', 'tapis_token'];

function getCookieNames(): string[] {
  const configured = (import.meta.env.VITE_TAPIS_TOKEN_COOKIE as string | undefined)?.trim();
  if (!configured) return DEFAULT_COOKIE_NAMES;
  return configured
    .split(',')
    .map((name) => name.trim())
    .filter(Boolean);
}

function readCookie(name: string): string | null {
  if (typeof document === 'undefined' || !document.cookie) return null;
  for (const part of document.cookie.split(';')) {
    const eq = part.indexOf('=');
    if (eq === -1) continue;
    if (part.slice(0, eq).trim() === name) {
      return part.slice(eq + 1).trim();
    }
  }
  return null;
}

/**
 * Turn a raw cookie value into a bare JWT string. Accepts a plain JWT, a
 * URL-encoded or quoted one, a "Bearer <jwt>" value, or a JSON object such as
 * {"access_token": "..."} / {"access_token": {"access_token": "..."}}.
 */
function extractJwt(rawValue: string): string | null {
  let value = rawValue.trim();
  try {
    value = decodeURIComponent(value);
  } catch {
    // not URL-encoded
  }
  value = value.replace(/^"(.*)"$/, '$1').trim();
  value = value.replace(/^Bearer\s+/i, '');

  if (value.startsWith('{')) {
    try {
      const obj = JSON.parse(value);
      const candidate =
        obj?.access_token?.access_token ?? obj?.access_token ?? obj?.token ?? obj?.jwt;
      return typeof candidate === 'string' ? candidate.trim() : null;
    } catch {
      return null;
    }
  }
  return value || null;
}

/**
 * Returns the Tapis access token from the host cookie if one is present,
 * well-formed and not expired; otherwise null.
 */
export function getTapisCookieToken(): string | null {
  for (const name of getCookieNames()) {
    const raw = readCookie(name);
    if (!raw) continue;
    const jwt = extractJwt(raw);
    if (!jwt) continue;
    const parsed = parseJwt(jwt);
    if (parsed?.isValid && !parsed.isExpired) {
      return parsed.raw;
    }
  }
  return null;
}

/** True when the portal is rendered inside another page (e.g. Tapis UI). */
export function isEmbedded(): boolean {
  try {
    return window.self !== window.top;
  } catch {
    // cross-origin parent: accessing window.top throws, so we are framed
    return true;
  }
}
