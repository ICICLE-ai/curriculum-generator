import React, { useState, useEffect } from 'react';
import { GraduationCap } from 'lucide-react';
import { parseJwt, type DecodedTapisJWT } from '../utils/jwt';
import { setStoredToken } from '../utils/storage';
import { TokenLoginForm } from '../components/login';
import { ThemeToggle } from '../components/ThemeToggle';

interface LoginPageProps {
  onLoginSuccess: (token: string) => void;
}

// The deployed site sits behind the pod's Tapis login, which hands the app its token in a cookie; the local dev server
// gets no cookie, so there you paste a token instead
const IS_LOCAL = typeof window !== 'undefined' && ['localhost', '127.0.0.1'].includes(window.location.hostname);

export const LoginPage: React.FC<LoginPageProps> = ({ onLoginSuccess }) => {
  const [tokenInput, setTokenInput] = useState<string>('');
  const [decodedInfo, setDecodedInfo] = useState<DecodedTapisJWT | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!tokenInput.trim()) {
      setDecodedInfo(null);
      setErrorMsg(null);
      return;
    }

    const parsed = parseJwt(tokenInput);
    setDecodedInfo(parsed);
    if (!parsed || !parsed.isValid) {
      setErrorMsg('Invalid JWT format. Must contain 3 base64-encoded segments.');
    } else if (parsed.isExpired) {
      setErrorMsg(`Token is expired (${parsed.formattedExpiresAt}). Please provide an active token.`);
    } else {
      setErrorMsg(null);
    }
  }, [tokenInput]);

  const handleConnect = (e: React.FormEvent) => {
    e.preventDefault();
    if (!tokenInput.trim()) {
      setErrorMsg('Please enter a Tapis access token.');
      return;
    }

    const parsed = parseJwt(tokenInput);
    if (!parsed || !parsed.isValid) {
      setErrorMsg('Invalid JWT token format.');
      return;
    }

    if (parsed.isExpired) {
      setErrorMsg('Cannot connect with an expired token. Please refresh or regenerate.');
      return;
    }

    setStoredToken(tokenInput.trim());
    onLoginSuccess(tokenInput.trim());
  };

  return (
    <div className="login-shell">
      <ThemeToggle className="login-theme-toggle" />
      <div className="card login-card">
        <div className="login-header">
          <div className="login-mark" aria-hidden="true">
            <GraduationCap size={24} />
          </div>
          <h1 className="page-title">Smart Curriculum Designer</h1>
          <p className="muted">
            {IS_LOCAL ? 'Local development: paste a Tapis access token.' : 'Your Tapis session has ended. Sign in again to continue.'}
          </p>
        </div>

        {IS_LOCAL ? (
          <TokenLoginForm
            tokenInput={tokenInput}
            setTokenInput={setTokenInput}
            decodedInfo={decodedInfo}
            errorMsg={errorMsg}
            onSubmit={handleConnect}
          />
        ) : (
          // reloading sends the browser through the pod's Tapis login, which sets a fresh cookie
          <button type="button" className="btn btn-primary btn-full" onClick={() => window.location.reload()}>
            Sign in with Tapis
          </button>
        )}
      </div>
    </div>
  );
};
