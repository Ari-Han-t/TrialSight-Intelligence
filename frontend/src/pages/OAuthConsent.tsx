import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { Wordmark } from "../components/Logo";
import { Button, Card, Notice, Spinner } from "../components/ui";
import { useAuth } from "../hooks/auth";
import { claude } from "../lib/api";
import type { ConsentInfo } from "../lib/types";

/** Where an app (such as Claude) asks to connect to the signed-in user's account. Reached from /oauth/authorize on the API. */
export function OAuthConsent() {
  const [params] = useSearchParams();
  const req = params.get("req") ?? "";
  const { me, logout } = useAuth();
  const [info, setInfo] = useState<ConsentInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"allow" | "deny" | null>(null);

  useEffect(() => {
    if (!req) {
      setError("This page is opened by an app that wants to connect. Start the connection from that app.");
      return;
    }
    let alive = true;
    claude
      .consentInfo(req)
      .then((i) => alive && setInfo(i))
      .catch((e) => alive && setError(e instanceof Error ? e.message : "Could not load the request"));
    return () => {
      alive = false;
    };
  }, [req]);

  const decide = async (decision: "allow" | "deny") => {
    setBusy(decision);
    setError(null);
    try {
      const { redirect_url } = await claude.consentDecide(req, decision);
      window.location.assign(redirect_url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not complete the request");
      setBusy(null);
    }
  };

  return (
    <div className="grid min-h-screen place-items-center px-4 py-10">
      <div className="w-full max-w-md space-y-5">
        <Wordmark size={30} />
        <Card className="space-y-4 p-5">
          {!info && !error && <Spinner label="Loading request" />}
          {error && !info && (
            <>
              <h1 className="text-xl">Cannot continue</h1>
              <Notice tone="bad" role="alert">
                {error}
              </Notice>
              <Link to="/" className="text-sm font-medium text-accent underline underline-offset-2">
                Go to TrialSight
              </Link>
            </>
          )}
          {info && (
            <>
              <h1 className="text-xl leading-snug">
                Connect <span className="break-words">{info.client_name}</span> to TrialSight?
              </h1>
              <p className="text-sm">
                Signed in as <strong>{me?.email ?? info.email}</strong>.{" "}
                <button type="button" onClick={logout} className="text-accent underline underline-offset-2 hover:text-accent-hover">
                  Not you?
                </button>
              </p>
              <div className="space-y-1.5 text-sm">
                <p className="font-medium">{info.client_name} will be able to:</p>
                <ul className="list-disc space-y-1 pl-5">
                  <li>see your projects and their documents</li>
                  <li>search the evidence in them and read the evidence table, risk of bias and effect sizes</li>
                  <li>ask questions on your behalf, which uses your model quota</li>
                </ul>
                <p className="text-muted">It cannot upload documents or change or delete your data.</p>
              </div>
              <p className="text-[13px] text-muted">
                After you choose, you are sent back to <span className="font-mono">{info.redirect_host}</span>. The app's name is chosen by the app and is not
                verified by TrialSight. You can disconnect it at any time in Settings.
              </p>
              {error && (
                <Notice tone="bad" role="alert">
                  {error}
                </Notice>
              )}
              <div className="flex justify-end gap-2">
                <Button onClick={() => void decide("deny")} disabled={busy !== null}>
                  {busy === "deny" ? "Denying" : "Deny"}
                </Button>
                <Button variant="primary" onClick={() => void decide("allow")} disabled={busy !== null}>
                  {busy === "allow" ? "Allowing" : "Allow"}
                </Button>
              </div>
            </>
          )}
        </Card>
      </div>
    </div>
  );
}
