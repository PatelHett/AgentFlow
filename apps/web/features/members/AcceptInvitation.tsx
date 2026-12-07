"use client";

import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { roleLabel } from "@/components/app-sidebar";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";

import { MembersApiError, acceptInvitation } from "./api";

export interface AcceptInvitationProps {
  token: string;
  accept?: typeof acceptInvitation;
}

type State =
  | { step: "idle" | "busy" }
  | { step: "joined"; role: string }
  | { step: "signed-out" }
  | { step: "failed"; message: string };

const article = (word: string) => (/^[aeiou]/i.test(word) ? "an" : "a");

/**
 * The page an invite link opens. Joining is an explicit button press (never on page load), so a
 * link preview or prefetch cannot use up the invitation.
 */
export function AcceptInvitation({ token, accept = acceptInvitation }: AcceptInvitationProps) {
  const [state, setState] = useState<State>({ step: "idle" });

  if (!token) {
    return (
      <Alert tone="danger" title="This invite link is incomplete.">
        Ask the person who invited you to copy the whole link again.
      </Alert>
    );
  }

  if (state.step === "joined") {
    const label = roleLabel(state.role);
    return (
      <Alert
        tone="success"
        title="You joined the organization."
        action={
          <Button asChild size="sm">
            <Link href="/workflows">Go to workflows</Link>
          </Button>
        }
      >
        You joined as {article(label)} {label}.
      </Alert>
    );
  }

  const submit = async () => {
    setState({ step: "busy" });
    try {
      const result = await accept(token);
      setState({ step: "joined", role: result.role });
    } catch (caught) {
      if (caught instanceof MembersApiError && caught.status === 401) {
        setState({ step: "signed-out" });
      } else if (caught instanceof MembersApiError && caught.status === 400) {
        setState({
          step: "failed",
          message:
            "This invitation cannot be used. It may have expired, been revoked or already used, or it was sent to a different email address than the one you are signed in with.",
        });
      } else {
        setState({
          step: "failed",
          message: "We could not reach AgentFlow. Check your connection, then try again.",
        });
      }
    }
  };

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        Sign in with the email address the invitation was sent to, then accept it to join the
        organization.
      </p>
      {state.step === "signed-out" && (
        <Alert
          tone="warning"
          title="Sign in first."
          action={
            <Button asChild size="sm" variant="outline">
              <Link href="/login">Sign in</Link>
            </Button>
          }
        >
          Sign in with the invited email address, then open this invite link again.
        </Alert>
      )}
      {state.step === "failed" && <Alert tone="danger">{state.message}</Alert>}
      <Button
        className="w-full"
        disabled={state.step === "busy"}
        onClick={() => {
          void submit();
        }}
      >
        {state.step === "busy" && (
          <Loader2 aria-hidden="true" className="motion-safe:animate-spin" />
        )}
        Accept invitation
      </Button>
    </div>
  );
}
