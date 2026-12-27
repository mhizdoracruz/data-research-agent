'use client';

import React, { useState } from 'react';
import { KeyRound, Lock, Mail, Sparkles, UserPlus } from 'lucide-react';
import {
  confirmPasswordReset,
  loginAccount,
  registerAccount,
  requestPasswordReset,
  startGoogleOAuth,
  type AuthUser,
} from '@/lib/auth-api';

type AuthMode = 'login' | 'register' | 'forgot' | 'reset';

interface AuthGateProps {
  onAuthenticated: (user: AuthUser) => void;
}

export function AuthGate({ onAuthenticated }: AuthGateProps) {
  const [mode, setMode] = useState<AuthMode>('login');
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [resetToken, setResetToken] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setSubmitting(true);

    try {
      if (mode === 'login') {
        const user = await loginAccount(email.trim(), password);
        onAuthenticated(user);
      } else if (mode === 'register') {
        const user = await registerAccount(email.trim(), password, fullName.trim());
        onAuthenticated(user);
      } else if (mode === 'forgot') {
        await requestPasswordReset(email.trim());
        setNotice(
          'If an account matches that email, password reset instructions have been sent.'
        );
      } else if (mode === 'reset') {
        await confirmPasswordReset(resetToken.trim(), newPassword);
        setNotice('Your password has been updated. You can now sign in.');
        setMode('login');
        setPassword('');
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Unable to complete your request.';
      setError(
        msg.includes('404') || msg.includes('Not Found')
          ? 'Password reset is not enabled on this environment yet. Please sign in with your password or Google.'
          : msg
      );
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col justify-between bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-4 sm:px-6">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-slate-900 text-white">
              <Sparkles className="h-4 w-4" />
            </div>
            <div>
              <h1 className="text-base font-semibold tracking-tight">Statyra Research Agent</h1>
              <p className="text-xs text-slate-500">
                Autonomous Data Research &amp; Econometric Analysis
              </p>
            </div>
          </div>
          <span className="text-xs font-medium text-slate-500">Statyra</span>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-md flex-1 items-center px-4 py-10">
        <div className="w-full rounded-2xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
          <div className="mb-6">
            <h2 className="text-xl font-semibold text-slate-900">
              {mode === 'login' && 'Sign in to your workspace'}
              {mode === 'register' && 'Create your researcher account'}
              {mode === 'forgot' && 'Forgot your password?'}
              {mode === 'reset' && 'Reset your password'}
            </h2>
            <p className="mt-1 text-xs text-slate-500">
              Access your private datasets, statistical runs, and downloadable reports.
            </p>
          </div>

          {error && (
            <div className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-700">
              {error}
            </div>
          )}

          {notice && (
            <div className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-xs text-emerald-700">
              {notice}
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            {mode === 'register' && (
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">
                  Full name
                </label>
                <div className="relative">
                  <UserPlus className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                  <input
                    type="text"
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                    placeholder="Dorathy Dominic"
                    className="w-full rounded-xl border border-slate-200 py-2 pl-9 pr-3 text-sm outline-none focus:border-indigo-500"
                  />
                </div>
              </div>
            )}

            {(mode === 'login' || mode === 'register' || mode === 'forgot') && (
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">
                  Email address
                </label>
                <div className="relative">
                  <Mail className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                  <input
                    type="email"
                    required
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@institution.org"
                    className="w-full rounded-xl border border-slate-200 py-2 pl-9 pr-3 text-sm outline-none focus:border-indigo-500"
                  />
                </div>
              </div>
            )}

            {(mode === 'login' || mode === 'register') && (
              <div>
                <div className="mb-1 flex items-center justify-between">
                  <label className="text-xs font-medium text-slate-700">Password</label>
                  {mode === 'login' && (
                    <button
                      type="button"
                      onClick={() => {
                        setError(null);
                        setNotice(null);
                        setMode('forgot');
                      }}
                      className="text-xs font-medium text-indigo-600 hover:underline"
                    >
                      Forgot password?
                    </button>
                  )}
                </div>
                <div className="relative">
                  <Lock className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                  <input
                    type="password"
                    required
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••"
                    className="w-full rounded-xl border border-slate-200 py-2 pl-9 pr-3 text-sm outline-none focus:border-indigo-500"
                  />
                </div>
              </div>
            )}

            {mode === 'reset' && (
              <>
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-700">
                    Reset token
                  </label>
                  <div className="relative">
                    <KeyRound className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                    <input
                      type="text"
                      required
                      value={resetToken}
                      onChange={(e) => setResetToken(e.target.value)}
                      placeholder="Paste reset token"
                      className="w-full rounded-xl border border-slate-200 py-2 pl-9 pr-3 text-sm outline-none focus:border-indigo-500"
                    />
                  </div>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-slate-700">
                    New password
                  </label>
                  <input
                    type="password"
                    required
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder="At least 8 characters"
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm outline-none focus:border-indigo-500"
                  />
                </div>
              </>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-xl bg-slate-900 px-4 py-2.5 text-sm font-medium text-white transition hover:bg-slate-800 disabled:opacity-60"
            >
              {submitting
                ? 'Please wait...'
                : mode === 'login'
                  ? 'Sign In'
                  : mode === 'register'
                    ? 'Create Account'
                    : mode === 'forgot'
                      ? 'Send Reset Link'
                      : 'Update Password'}
            </button>
          </form>

          {(mode === 'login' || mode === 'register') && (
            <>
              <div className="my-5 flex items-center gap-3 text-xs text-slate-400">
                <span className="h-px flex-1 bg-slate-200" />
                <span>or</span>
                <span className="h-px flex-1 bg-slate-200" />
              </div>

              <button
                type="button"
                onClick={() => startGoogleOAuth('/')}
                className="w-full rounded-xl border border-slate-200 bg-white px-4 py-2.5 text-sm font-medium text-slate-800 transition hover:bg-slate-50"
              >
                Continue with Google
              </button>
            </>
          )}

          <div className="mt-6 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
            {mode === 'login' ? (
              <button
                type="button"
                onClick={() => {
                  setError(null);
                  setNotice(null);
                  setMode('register');
                }}
                className="font-medium text-indigo-600 hover:underline"
              >
                Need an account? Register
              </button>
            ) : (
              <button
                type="button"
                onClick={() => {
                  setError(null);
                  setNotice(null);
                  setMode('login');
                }}
                className="font-medium text-indigo-600 hover:underline"
              >
                Back to sign in
              </button>
            )}

            {mode === 'forgot' && (
              <button
                type="button"
                onClick={() => setMode('reset')}
                className="font-medium text-slate-600 hover:underline"
              >
                Have a reset token?
              </button>
            )}
          </div>
        </div>
      </main>

      <footer className="border-t border-slate-200 bg-white py-4 text-center text-xs text-slate-500">
        Statyra Research Agent &middot; Created by Dorathy Dominic
      </footer>
    </div>
  );
}