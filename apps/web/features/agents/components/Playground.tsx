import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

import type { PlaygroundResult } from "../agentApi";

export interface PlaygroundProps {
  /** The Playground runs the saved Draft: unsaved edits must be saved first. */
  dirty: boolean;
  disabled: boolean;
  onRun: (input: string) => Promise<PlaygroundResult>;
}

export function Playground({ dirty, disabled, onRun }: PlaygroundProps) {
  const [input, setInput] = useState("");
  const [result, setResult] = useState<PlaygroundResult | null>(null);
  const [error, setError] = useState("");
  const [running, setRunning] = useState(false);

  const blocked = disabled || dirty || running || input.trim().length === 0;

  const run = async () => {
    setRunning(true);
    setError("");
    try {
      setResult(await onRun(input));
    } catch (caught) {
      setResult(null);
      setError(caught instanceof Error ? caught.message : "The Playground run failed.");
    } finally {
      setRunning(false);
    }
  };

  return (
    <section aria-labelledby="playground-heading" className="space-y-3">
      <h2 id="playground-heading" className="text-lg font-medium">
        Playground
      </h2>
      <p className="text-xs text-muted-foreground">
        Runs the saved Draft. Read-only Tools run for real and count toward your quotas. Sensitive
        Tools are never executed here: they are shown as &quot;would have called&quot;.
      </p>
      <div className="space-y-1.5">
        <Label htmlFor="playground-input">Test input</Label>
        <Textarea
          id="playground-input"
          value={input}
          onChange={(event) => {
            setInput(event.target.value);
          }}
        />
      </div>
      <Button
        type="button"
        size="sm"
        disabled={blocked}
        onClick={() => {
          void run();
        }}
      >
        {running ? "Running..." : "Run Draft"}
      </Button>
      {dirty && <p className="text-xs text-muted-foreground">Save the Draft to test your edits.</p>}
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {result && (
        <div aria-label="Playground result" className="space-y-2 rounded-md border p-3 text-sm">
          <p>
            Status: <strong>{result.status}</strong>
          </p>
          {result.error && <p className="text-destructive">{result.error}</p>}
          {result.output && (
            <pre className="overflow-x-auto rounded bg-muted p-2 text-xs">
              {JSON.stringify(result.output, null, 2)}
            </pre>
          )}
          {result.tool_calls.length > 0 && (
            <ul aria-label="Tool calls" className="list-disc pl-5">
              {result.tool_calls.map((call, index) => (
                <li key={`${call.tool}-${String(index)}`}>
                  <span className="font-mono">{call.tool}</span>
                  {call.executed ? " ran" : " was not executed"}
                </li>
              ))}
            </ul>
          )}
          {result.would_have_called.map((attempt, index) => (
            <p
              key={`${attempt.tool}-${String(index)}`}
              className="rounded bg-amber-50 p-2 dark:bg-amber-500/10"
            >
              Would have called <span className="font-mono">{attempt.tool}</span> with{" "}
              <code>{JSON.stringify(attempt.arguments)}</code>
            </p>
          ))}
        </div>
      )}
    </section>
  );
}
