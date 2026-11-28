"use client";

import type { WorkflowGraph } from "@agentflow/workflow-schema";
import { Loader2, Send, Sparkles, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";

import {
  buildHistory,
  describeChatError,
  generateWorkflow,
  type ChatError,
  type ChatTurn,
  type WorkflowProposal,
} from "./chatApi";

export interface AssistantPanelProps {
  organizationId: string;
  /** The canvas as it is now (sent even when it does not validate yet), or null when empty. */
  currentGraph: WorkflowGraph | null;
  /** The canvas has unsaved changes: Apply asks before replacing them. */
  dirty: boolean;
  /** Replace the canvas with the proposed graph (an undoable, unsaved edit). */
  onApply: (graph: unknown) => void;
  onClose: () => void;
  hidden?: boolean;
}

type Turn =
  | { id: number; role: "user"; content: string }
  | { id: number; role: "assistant"; content: string; proposal: WorkflowProposal };

const FALLBACK_REPLY = "Here is a proposal.";

/** What the model sees of an assistant turn: its reply and the questions it asked. */
function historyContent(turn: Turn): string {
  if (turn.role === "user") return turn.content;
  const questions = turn.proposal.clarification_questions;
  return questions.length > 0 ? `${turn.content}\n${questions.join("\n")}` : turn.content;
}

export function AssistantPanel({
  organizationId,
  currentGraph,
  dirty,
  onApply,
  onClose,
  hidden,
}: AssistantPanelProps) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState("");
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState<ChatError | null>(null);
  const nextId = useRef(1);
  const logRef = useRef<HTMLDivElement>(null);
  const inputId = useId();
  const headingId = useId();

  useEffect(() => {
    const log = logRef.current;
    if (log) log.scrollTop = log.scrollHeight;
  }, [turns.length, waiting]);

  const send = async () => {
    const description = draft.trim();
    if (description === "" || waiting) return;
    const history: ChatTurn[] = buildHistory(
      turns.map((t) => ({ role: t.role, content: historyContent(t) })),
    );
    const userTurn: Turn = { id: nextId.current++, role: "user", content: description };
    setTurns((all) => [...all, userTurn]);
    setDraft("");
    setError(null);
    setWaiting(true);
    try {
      const proposal = await generateWorkflow(organizationId, {
        description,
        history,
        current_graph: currentGraph,
      });
      const content = proposal.reply?.trim() ? proposal.reply : FALLBACK_REPLY;
      setTurns((all) => [...all, { id: nextId.current++, role: "assistant", content, proposal }]);
    } catch (caught) {
      // The message goes back to the box so the person can send it again.
      setTurns((all) => all.filter((t) => t.id !== userTurn.id));
      setDraft(description);
      setError(describeChatError(caught));
    } finally {
      setWaiting(false);
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void send();
    }
  };

  return (
    <section
      aria-labelledby={headingId}
      hidden={hidden}
      className={`${hidden ? "hidden" : "flex"} w-[22rem] shrink-0 flex-col border-l bg-background`}
    >
      <header className="flex items-center gap-2 border-b bg-card px-4 py-2">
        <Sparkles aria-hidden className="size-4 text-primary" />
        <h2 id={headingId} className="text-sm font-semibold">
          AI assistant
        </h2>
        <Button
          type="button"
          size="icon"
          variant="ghost"
          className="ml-auto size-8"
          aria-label="Close AI assistant"
          onClick={onClose}
        >
          <X aria-hidden />
        </Button>
      </header>

      <div
        ref={logRef}
        role="log"
        aria-label="Conversation"
        aria-live="polite"
        aria-busy={waiting}
        className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4"
      >
        {turns.length === 0 && (
          <p className="text-sm text-muted-foreground">
            Describe the workflow you want, for example &ldquo;read my 5 unread emails and summarize
            them&rdquo;. The assistant proposes a graph; nothing changes on the canvas until you
            click Apply, and nothing is saved until you click Save.
          </p>
        )}
        {turns.map((turn) =>
          turn.role === "user" ? (
            <div key={turn.id} className="flex justify-end">
              <p className="max-w-[85%] whitespace-pre-wrap break-words rounded-lg bg-primary px-3 py-2 text-sm text-primary-foreground">
                <span className="sr-only">You: </span>
                {turn.content}
              </p>
            </div>
          ) : (
            <AssistantTurn key={turn.id} turn={turn} dirty={dirty} onApply={onApply} />
          ),
        )}
      </div>

      <div className="space-y-2 border-t bg-card p-3">
        <p role="status" className="flex items-center gap-2 text-xs text-muted-foreground">
          {waiting && (
            <>
              <Loader2 aria-hidden className="size-3 animate-spin" />
              The assistant is thinking…
            </>
          )}
        </p>
        {error && (
          <div
            role="alert"
            className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
          >
            {error.message}
            {error.link && (
              <>
                {" "}
                <Link href={error.link.href} className="font-medium underline">
                  {error.link.label}
                </Link>
              </>
            )}
          </div>
        )}
        <label htmlFor={inputId} className="sr-only">
          Message to the assistant
        </label>
        <Textarea
          id={inputId}
          value={draft}
          disabled={waiting}
          rows={3}
          placeholder="Describe the workflow or what to change…"
          aria-describedby={`${inputId}-hint`}
          onChange={(event) => {
            setDraft(event.target.value);
          }}
          onKeyDown={onKeyDown}
        />
        <div className="flex items-center gap-2">
          <p id={`${inputId}-hint`} className="text-xs text-muted-foreground">
            Enter sends, Shift+Enter adds a line.
          </p>
          <Button
            type="button"
            size="sm"
            className="ml-auto"
            disabled={waiting || draft.trim() === ""}
            onClick={() => void send()}
          >
            <Send aria-hidden />
            Send
          </Button>
        </div>
      </div>
    </section>
  );
}

function AssistantTurn({
  turn,
  dirty,
  onApply,
}: {
  turn: Extract<Turn, { role: "assistant" }>;
  dirty: boolean;
  onApply: (graph: unknown) => void;
}) {
  const { proposal } = turn;
  const questions = proposal.clarification_questions;
  return (
    <div className="space-y-2">
      <div className="max-w-[95%] space-y-2 rounded-lg bg-muted px-3 py-2 text-sm">
        <p className="whitespace-pre-wrap break-words">
          <span className="sr-only">Assistant: </span>
          {turn.content}
        </p>
        {questions.length > 0 && (
          <>
            <ul aria-label="Questions from the assistant" className="list-disc space-y-1 pl-5">
              {questions.map((question) => (
                <li key={question}>{question}</li>
              ))}
            </ul>
            <p className="text-xs text-muted-foreground">Answer in the message box below.</p>
          </>
        )}
      </div>
      <ProposalCard proposal={proposal} dirty={dirty} onApply={onApply} />
    </div>
  );
}

function nodeCount(graph: unknown): number {
  const nodes = (graph as { nodes?: unknown } | null)?.nodes;
  return Array.isArray(nodes) ? nodes.length : 0;
}

function ProposalCard({
  proposal,
  dirty,
  onApply,
}: {
  proposal: WorkflowProposal;
  dirty: boolean;
  onApply: (graph: unknown) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [applied, setApplied] = useState(false);
  const titleId = useId();
  const count = nodeCount(proposal.graph);
  const { validation } = proposal;
  const errors = validation.issues.filter((issue) => issue.severity === "error");

  const apply = () => {
    setConfirming(false);
    setApplied(true);
    onApply(proposal.graph);
  };

  return (
    <article
      aria-labelledby={titleId}
      className="space-y-3 rounded-lg border bg-card p-3 text-sm shadow-sm"
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <h3 id={titleId} className="font-semibold">
          Proposed workflow
        </h3>
        <span className="text-xs text-muted-foreground">
          {count === 1 ? "1 node" : `${String(count)} nodes`}
        </span>
        <span
          className={
            validation.valid
              ? "ml-auto rounded-full bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200"
              : "ml-auto rounded-full bg-destructive/10 px-2 py-0.5 text-xs font-medium text-destructive"
          }
        >
          {validation.valid
            ? "Valid"
            : `${String(validation.error_count)} ${validation.error_count === 1 ? "error" : "errors"}`}
        </span>
      </div>

      {proposal.explanations.length > 0 && (
        <section className="space-y-1">
          <h4 className="text-xs font-medium text-muted-foreground">What each node does</h4>
          <ul className="space-y-1">
            {proposal.explanations.map((item) => (
              <li key={item.node_id} className="flex gap-2">
                <code className="shrink-0 rounded bg-muted px-1 text-xs">{item.node_id}</code>
                <span>{item.explanation}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {proposal.warnings.length > 0 && (
        <section className="space-y-1">
          <h4 className="text-xs font-medium text-amber-700 dark:text-amber-300">Warnings</h4>
          <ul className="list-disc space-y-1 pl-5 text-amber-800 dark:text-amber-200">
            {proposal.warnings.map((warning) => (
              <li key={warning.message}>{warning.message}</li>
            ))}
          </ul>
        </section>
      )}

      {errors.length > 0 && (
        <section className="space-y-1">
          <h4 className="text-xs font-medium text-destructive">Validation errors</h4>
          <ul className="list-disc space-y-1 pl-5 text-destructive">
            {errors.map((issue, index) => (
              <li key={`${issue.code}-${issue.node_id ?? ""}-${String(index)}`}>{issue.message}</li>
            ))}
          </ul>
          <p className="text-xs text-muted-foreground">
            You can still apply it and fix these in the editor.
          </p>
        </section>
      )}

      {count > 0 &&
        (confirming ? (
          <div className="space-y-2 rounded-md border border-amber-300 bg-amber-50 p-2 text-xs dark:border-amber-800 dark:bg-amber-950">
            <p>
              The canvas has unsaved changes. Replace it with this proposal? You can undo
              afterwards.
            </p>
            <div className="flex gap-2">
              <Button type="button" size="sm" onClick={apply}>
                Replace canvas
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => {
                  setConfirming(false);
                }}
              >
                Cancel
              </Button>
            </div>
          </div>
        ) : (
          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant={applied ? "outline" : "default"}
              onClick={() => {
                if (dirty) setConfirming(true);
                else apply();
              }}
            >
              Apply to canvas
            </Button>
            {applied && (
              <span className="text-xs text-muted-foreground">
                Applied. Undo to go back; Save to keep it.
              </span>
            )}
          </div>
        ))}
    </article>
  );
}
