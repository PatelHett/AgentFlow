import { Sparkles } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

import type { NodeType, WorkflowNode } from "../model/catalog";
import { configDiff, type FieldChange } from "./configDiff";
import {
  fillProblem,
  suggestConfig,
  type FillProblem,
  type SuggestConfigResponse,
} from "./fillApi";

const PLACEHOLDERS: Partial<Record<NodeType, string>> = {
  "trigger.schedule": "every weekday at 9am IST",
  "action.http": "POST the summary to https://example.com/hook",
  "action.tool": "read my 5 newest unread emails",
  "action.transform": "keep only the subject and sender of each email",
  "condition.branch": "continue only when there are unread emails",
  "control.join": "wait for every path to finish",
  "control.for_each": "go through each email from the previous step",
  "agent.llm": "summarize the emails from the previous step",
  "agent.run": "summarize the emails from the previous step",
  "approval.human": "ask me before sending the reply",
};

export interface AiFillBoxProps {
  organizationId: string;
  node: WorkflowNode;
  /** The canvas as it is now; read when Suggest is clicked so the request is never stale. */
  graph: () => unknown;
  /** Called with the suggested config on Apply (merged into the node through normal editor state). */
  onApply: (config: Record<string, unknown>) => void;
}

type Status =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "error"; problem: FillProblem }
  | { kind: "preview"; suggestion: SuggestConfigResponse; changes: FieldChange[] };

/**
 * ADR-034 "AI fill": describe the node, get a proposed config, review it as a diff, Apply or
 * Discard. Nothing changes until Apply. Mount it with `key={node.id}` so a selection change drops
 * a pending suggestion.
 */
export function AiFillBox({ organizationId, node, graph, onApply }: AiFillBoxProps) {
  const [instruction, setInstruction] = useState("");
  const [status, setStatus] = useState<Status>({ kind: "idle" });
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const inputId = `${node.id}-ai-fill`;
  const loading = status.kind === "loading";

  const suggest = async () => {
    const current = node.config as Record<string, unknown>;
    setStatus({ kind: "loading" });
    try {
      const suggestion = await suggestConfig(organizationId, {
        node_type: node.type,
        node_id: node.id,
        instruction: instruction.trim(),
        current_config: current,
        graph: graph(),
      });
      if (!mounted.current) return;
      setStatus({
        kind: "preview",
        suggestion,
        changes: configDiff(node.type, current, suggestion.config),
      });
    } catch (error) {
      if (mounted.current) setStatus({ kind: "error", problem: fillProblem(error) });
    }
  };

  return (
    <section
      aria-label="AI fill"
      className="space-y-2 rounded-lg border bg-card p-3 text-card-foreground shadow-sm"
    >
      <Label htmlFor={inputId} className="flex items-center gap-1.5">
        <Sparkles aria-hidden className="size-3.5 text-muted-foreground" />
        Describe what this node should do
      </Label>
      <Textarea
        id={inputId}
        rows={2}
        className="min-h-0 text-sm"
        placeholder={PLACEHOLDERS[node.type] ?? "what should this node do?"}
        value={instruction}
        onChange={(event) => {
          setInstruction(event.target.value);
        }}
      />
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs text-muted-foreground">Review before it changes anything.</p>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={loading || instruction.trim() === ""}
          onClick={() => void suggest()}
        >
          {loading ? "Thinking…" : "Suggest"}
        </Button>
      </div>

      {status.kind === "error" && (
        <p role="alert" className="text-xs text-destructive">
          {status.problem.message}
          {status.problem.link && (
            <>
              {" "}
              <a href={status.problem.link.href} className="underline">
                {status.problem.link.label}
              </a>
            </>
          )}
        </p>
      )}

      {status.kind === "preview" && (
        <section aria-label="Suggested settings" className="space-y-2 border-t pt-2">
          <p className="text-xs">{status.suggestion.explanation}</p>
          {status.changes.length === 0 ? (
            <p className="text-xs text-muted-foreground">No changes suggested.</p>
          ) : (
            <dl className="space-y-1.5 text-xs">
              {status.changes.map((change) => (
                <div key={change.key}>
                  <dt className="font-medium">{change.label}</dt>
                  <dd className="space-y-0.5">
                    <Value text={change.current} json={change.json} tone="old" />
                    <Value text={change.suggested} json={change.json} tone="new" />
                  </dd>
                </div>
              ))}
            </dl>
          )}
          {status.suggestion.warnings.length > 0 && (
            <ul
              aria-label="Warnings"
              className="space-y-0.5 rounded-md border border-amber-500/50 bg-amber-500/10 p-2 text-xs"
            >
              {status.suggestion.warnings.map((warning) => (
                <li key={warning}>{warning}</li>
              ))}
            </ul>
          )}
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => {
                setStatus({ kind: "idle" });
              }}
            >
              Discard
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={status.changes.length === 0}
              onClick={() => {
                onApply(status.suggestion.config);
                setStatus({ kind: "idle" });
              }}
            >
              Apply
            </Button>
          </div>
        </section>
      )}
    </section>
  );
}

function Value({ text, json, tone }: { text: string; json: boolean; tone: "old" | "new" }) {
  const style =
    tone === "old"
      ? "text-muted-foreground line-through decoration-muted-foreground/50"
      : "text-emerald-700 dark:text-emerald-400";
  const sign = tone === "old" ? "−" : "+";
  const label = tone === "old" ? "Current" : "Suggested";
  if (json) {
    return (
      <pre
        aria-label={label}
        className={`overflow-x-auto whitespace-pre-wrap break-all rounded bg-muted/50 p-1.5 font-mono text-[11px] ${tone === "old" ? "text-muted-foreground" : style}`}
      >
        {text}
      </pre>
    );
  }
  return (
    <p aria-label={label} className="break-all">
      <span aria-hidden className="mr-1 text-muted-foreground">
        {sign}
      </span>
      <span className={style}>{text}</span>
    </p>
  );
}
