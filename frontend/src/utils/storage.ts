import { getTapisCookieToken } from './tapisCookie';

const ACCESS_TOKEN_KEY = 'tapis_access_token';
const REFRESH_TOKEN_KEY = 'tapis_refresh_token';
const LEGACY_NRP_KEY = 'nrp_llm_api_key';

export type TokenSource = 'cookie' | 'local';

/**
 * Where the active access token comes from: the cookie Tapis UI delivers when
 * the portal is embedded there, or the token the user entered on the login page.
 */
export function getTokenSource(): TokenSource | null {
  if (getTapisCookieToken()) return 'cookie';
  return getLocalToken() ? 'local' : null;
}

/**
 * The active access token. A valid token from the Tapis UI cookie wins, so an
 * embedded session always follows the host's current token (including when
 * Tapis UI refreshes it); otherwise the token saved by the login page is used.
 */
export function getStoredToken(): string | null {
  return getTapisCookieToken() ?? getLocalToken();
}

function getLocalToken(): string | null {
  try {
    return localStorage.getItem(ACCESS_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string): void {
  try {
    if (token) {
      localStorage.setItem(ACCESS_TOKEN_KEY, token.trim());
    } else {
      localStorage.removeItem(ACCESS_TOKEN_KEY);
    }
  } catch (err) {
    console.error('Failed to store access token:', err);
  }
}

export function getStoredRefreshToken(): string | null {
  try {
    return localStorage.getItem(REFRESH_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setStoredRefreshToken(token: string): void {
  try {
    if (token) {
      localStorage.setItem(REFRESH_TOKEN_KEY, token.trim());
    } else {
      localStorage.removeItem(REFRESH_TOKEN_KEY);
    }
  } catch (err) {
    console.error('Failed to store refresh token:', err);
  }
}

// Older portal versions saved the user's NRP key here; jobs now use the project's LLM proxy, so erase any left over
try {
  localStorage.removeItem(LEGACY_NRP_KEY);
} catch {
  // storage unavailable (e.g. private mode): nothing was saved
}

export function clearStoredTokens(): void {
  try {
    localStorage.removeItem(ACCESS_TOKEN_KEY);
    localStorage.removeItem(REFRESH_TOKEN_KEY);
  } catch (err) {
    console.error('Failed to clear tokens:', err);
  }
}
