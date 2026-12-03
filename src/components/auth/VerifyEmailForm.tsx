"use client";

import { useEffect, useState } from "react";
import { LogoMark } from "@/components/brand/Logo";
import { verifyEmail } from "@/lib/auth";
import { EMAIL_VERIFY } from "@/lib/constants";

type State = "reading" | "missing" | "expired" | "done";

/**
 * The page a verification e-mail links to: `/verify-email/#token=…`. The
 * token is read from the fragment (never a query string, so it reaches no
 * server, log or analytics), wiped from the address bar and the history at
 * once, and sent to the API once.
 */
export function VerifyEmailForm() {
  const [state, setState] = useState<State>("reading");

  useEffect(() => {
    const token = new URLSearchParams(window.location.hash.slice(1)).get("token");
    if (window.location.hash) window.history.replaceState(null, "", window.location.pathname);
    // "reading" shows "Checking your link" until the API answers.
    const outcome: Promise<State> = token
      ? verifyEmail(token).then(
          () => "done",
          () => "expired",
        )
      : Promise.resolve("missing");
    outcome.then(setState);
  }, []);

  return (
    <div className="mx-auto w-full max-w-md text-center">
      <LogoMark className="mx-auto mb-6 h-6 text-brand-fg" />
      <h1 className="text-2xl font-bold tracking-tight sm:text-3xl">{EMAIL_VERIFY.h1}</h1>
      <p role="status" className="mt-6 text-text-secondary">
        {state === "done"
          ? EMAIL_VERIFY.done
          : state === "expired"
            ? EMAIL_VERIFY.expired
            : state === "missing"
              ? EMAIL_VERIFY.missing
              : EMAIL_VERIFY.working}
      </p>
      {(state === "done" || state === "expired") && (
        <a href="/dashboard/" className="mt-6 inline-block text-accent hover:underline">
          {EMAIL_VERIFY.toDashboard}
        </a>
      )}
    </div>
  );
}
