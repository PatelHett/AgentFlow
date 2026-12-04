"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { ApiError, getMe, type Membership } from "@/lib/apiClient";

export interface MembershipState {
  status: "loading" | "ready" | "error";
  membership: Membership | null;
  userId: string | null;
  /** A plain-language reason when status is "error". */
  error: string;
  retry: () => void;
}

export const NO_ORGANIZATION =
  "You are not a member of any organization yet. Ask an Admin or Owner to invite you.";
export const SESSION_FAILED =
  "We could not load your account. Check your connection, then try again.";

/**
 * The signed-in user's first membership, as every page in the app uses it. A signed-out visitor is
 * sent to the login page.
 */
export function useMembership(): MembershipState {
  const router = useRouter();
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<Omit<MembershipState, "retry">>({
    status: "loading",
    membership: null,
    userId: null,
    error: "",
  });

  useEffect(() => {
    const live = { cancelled: false };
    void (async () => {
      try {
        const me = await getMe();
        if (live.cancelled) return;
        const first = me.memberships[0];
        setState(
          first
            ? { status: "ready", membership: first, userId: me.user_id, error: "" }
            : { status: "error", membership: null, userId: me.user_id, error: NO_ORGANIZATION },
        );
      } catch (caught) {
        if (live.cancelled) return;
        if (caught instanceof ApiError && caught.status === 401) router.replace("/login");
        else setState({ status: "error", membership: null, userId: null, error: SESSION_FAILED });
      }
    })();
    return () => {
      live.cancelled = true;
    };
  }, [router, attempt]);

  const retry = useCallback(() => {
    setState({ status: "loading", membership: null, userId: null, error: "" });
    setAttempt((n) => n + 1);
  }, []);

  return { ...state, retry };
}
