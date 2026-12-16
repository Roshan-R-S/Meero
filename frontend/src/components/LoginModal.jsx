import { useState } from "react";
import { login } from "../api";

export default function LoginModal({ open, onSuccess }) {
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  if (!open) return null;

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (!password || submitting) return;
    setSubmitting(true);
    setError("");
    try {
      await login(password);
      setPassword("");
      onSuccess?.();
    } catch (err) {
      setError(err?.message || "Authentication failed.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Session sign in"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-md p-4"
    >
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-sm rounded-2xl border bg-neutral-950/95 p-6 shadow-2xl"
        style={{ borderColor: "var(--th-border)" }}
      >
        <h2
          className="font-orbitron text-sm font-bold uppercase tracking-widest"
          style={{ color: "var(--th-primary)" }}
        >
          Sign in to Meero
        </h2>
        <p className="mt-1.5 text-xs" style={{ color: "var(--th-text-dim)" }}>
          Enter your local session password to connect.
        </p>

        <label className="mt-4 block text-xs font-mono uppercase tracking-wider" style={{ color: "var(--th-text)" }}>
          Password
          <input
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoFocus
            required
            aria-label="Session password"
            className="mt-1.5 w-full rounded-lg border bg-black/60 px-3 py-2 text-sm text-white outline-none focus:ring-1"
            style={{ borderColor: "var(--th-border)" }}
          />
        </label>

        {error && (
          <p role="alert" className="mt-2 text-xs text-red-400">
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={submitting || !password}
          className="mt-4 w-full rounded-lg px-4 py-2 text-xs font-semibold uppercase tracking-widest text-black transition hover:brightness-110 disabled:opacity-50"
          style={{ background: "var(--th-primary)" }}
        >
          {submitting ? "Signing in..." : "Sign in"}
        </button>
      </form>
    </div>
  );
}
