import React from 'react';
import { clearStoredTokens, getTokenSource } from '../../utils/storage';

export const SignInCard: React.FC = () => {
  // A session from the Tapis UI cookie is renewed by signing in to Tapis UI; clearing the saved token here
  // would only bring back the same cookie on reload
  const fromTapisUi = getTokenSource() === 'cookie';
  return (
    <div className="stack-sm">
      <strong>Your session has expired</strong>
      <p className="muted mb-0">
        {fromTapisUi
          ? 'Sign in to Tapis UI again, then reload this page. Your conversation will still be here.'
          : 'Please sign in again. Your conversation will still be here.'}
      </p>
      <div>
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => {
            if (!fromTapisUi) clearStoredTokens();
            window.location.reload();
          }}
        >
          {fromTapisUi ? 'Reload' : 'Sign in again'}
        </button>
      </div>
    </div>
  );
};
