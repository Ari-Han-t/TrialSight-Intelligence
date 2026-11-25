import { useState, type FormEvent } from "react";
import { Navigate, useLocation } from "react-router";
import { DraftNote } from "../components/Layout";
import { Wordmark } from "../components/Logo";
import { Button, Card, Field, Input } from "../components/ui";
import { useAuth } from "../hooks/auth";
import { ApiError } from "../lib/api";
import { safeNext } from "../lib/nav";

export function Login() {
  const { me, login, signup } = useAuth();
  const location = useLocation();
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (me) return <Navigate to={safeNext(location.state)} replace />;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await (mode === "login" ? login(email, password) : signup(email, password));
    } catch (err) {
      setError(
        err instanceof ApiError && err.status === 422
          ? "Enter a valid email address and a password of 8 to 72 characters."
          : err instanceof Error
            ? err.message
            : "Something went wrong.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid min-h-screen place-items-center px-4 py-10">
      <div className="w-full max-w-md space-y-6">
        <Wordmark size={34} />
        <div>
          <h1 className="text-3xl leading-tight">Evidence from trial papers, with the page it came from.</h1>
          <p className="mt-2 text-sm text-muted">
            Add trial papers, ask questions, and get answers, evidence tables and risk-of-bias drafts where every statement points to a page you can check.
          </p>
        </div>
        <Card className="p-5">
          <form onSubmit={submit} className="space-y-4" aria-label={mode === "login" ? "Sign in" : "Create account"}>
            <h2 className="text-lg">{mode === "login" ? "Sign in" : "Create an account"}</h2>
            <Field label="Email">
              {(id) => <Input id={id} type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />}
            </Field>
            <Field label="Password" hint={mode === "signup" ? "8 to 72 characters." : undefined}>
              {(id) => (
                <Input
                  id={id}
                  type="password"
                  autoComplete={mode === "login" ? "current-password" : "new-password"}
                  required
                  minLength={8}
                  maxLength={72}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              )}
            </Field>
            {error && (
              <p role="alert" className="rounded-md bg-bad-bg px-3 py-2 text-sm text-bad-ink">
                {error}
              </p>
            )}
            <Button type="submit" variant="primary" className="w-full" disabled={busy}>
              {busy ? "Please wait" : mode === "login" ? "Sign in" : "Create account"}
            </Button>
            <p className="text-sm text-muted">
              {mode === "login" ? "No account yet? " : "Already registered? "}
              <button
                type="button"
                className="font-medium text-accent underline underline-offset-2 hover:text-accent-hover"
                onClick={() => {
                  setMode(mode === "login" ? "signup" : "login");
                  setError(null);
                }}
              >
                {mode === "login" ? "Create one" : "Sign in"}
              </button>
            </p>
          </form>
        </Card>
        <DraftNote />
      </div>
    </div>
  );
}
