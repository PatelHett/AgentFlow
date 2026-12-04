"use client";

import { Loader2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState, type SyntheticEvent } from "react";

import { Wordmark } from "@/components/wordmark";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);

  const submit = async (event: SyntheticEvent) => {
    event.preventDefault();
    setPending(true);
    setError("");
    try {
      const response = await fetch("/api/session", {
        method: "POST",
        credentials: "same-origin",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ email, password }),
      });
      if (response.ok) {
        router.replace("/workflows");
        return;
      }
      const body = (await response.json().catch(() => null)) as { detail?: string } | null;
      setError(body?.detail ?? "Sign-in failed. Check your email and password, then try again.");
    } catch {
      setError("We could not reach AgentFlow. Check your connection, then try again.");
    } finally {
      setPending(false);
    }
  };

  return (
    <div className="app-theme min-h-screen bg-background text-foreground">
      <div className="flex min-h-screen flex-col items-center justify-center bg-muted/40 px-4 py-10">
        <main className="w-full max-w-sm space-y-6">
          <div className="flex justify-center">
            <Wordmark />
          </div>
          <div className="space-y-5 rounded-xl border bg-card p-6 shadow-sm">
            <div className="space-y-1.5 text-center">
              <h1 className="text-xl font-semibold tracking-tight">Sign in to AgentFlow</h1>
              <p className="text-sm text-muted-foreground">
                Enter your work email. Production deployments also need the password an
                administrator set for you; the development sign-in needs only the email of an
                existing user.
              </p>
            </div>
            <form
              onSubmit={(event) => {
                void submit(event);
              }}
              className="space-y-4"
            >
              <div className="space-y-1.5">
                <Label htmlFor="email">Email</Label>
                <Input
                  id="email"
                  type="email"
                  autoComplete="email"
                  placeholder="you@company.com"
                  required
                  value={email}
                  onChange={(event) => {
                    setEmail(event.target.value);
                  }}
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="password">Password</Label>
                <Input
                  id="password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(event) => {
                    setPassword(event.target.value);
                  }}
                />
              </div>
              {error && <Alert tone="danger">{error}</Alert>}
              <Button type="submit" disabled={pending} className="w-full">
                {pending && <Loader2 aria-hidden="true" className="motion-safe:animate-spin" />}
                Sign in
              </Button>
            </form>
          </div>
        </main>
      </div>
    </div>
  );
}
