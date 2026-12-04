import type { PortField, WorkflowGraph } from "@agentflow/workflow-schema";
import { MousePointerClick, Trash2 } from "lucide-react";
import { useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

import { configFieldsFor, specFor, type ConfigField, type WorkflowNode } from "../model/catalog";
import type { Connection } from "@/features/connections/api";

import { AiFillBox } from "../fill/AiFillBox";
import { NodeIcon } from "./nodeVisuals";

import { BranchEditor, ForEachBodyEditor, JoinEdges, type EditFn } from "./ControlFlowPanels";

export interface ConfigPanelProps {
  node: WorkflowNode | null;
  onConfigChange: (id: string, patch: Record<string, unknown>) => void;
  onRename: (id: string, label: string) => void;
  onDelete: (id: string) => void;
  /** One-click upgrade of a deprecated agent.llm node; absent when Agents are not available. */
  onUpgrade?: (id: string) => void;
  /** ADR-024: structural edits (Branch cases, For-Each body, Join paths) and the graph's edges. */
  onEdit?: EditFn;
  edges?: NonNullable<WorkflowGraph["edges"]>;
  /** ADR-033: the signed-in person's own connections. While unknown (not loaded, or the list is
   * unavailable) a Connection field stays a plain text box so a saved id is never lost. */
  connections?: Connection[];
  /** ADR-034 AI fill. Absent, or read-only, hides the box. */
  aiFill?: { organizationId: string; graph: () => unknown; readOnly?: boolean };
}

const SELECT = "select-field w-full";

/** A titled group of fields. */
function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="space-y-3 border-t px-4 py-4">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {title}
      </h3>
      {children}
    </section>
  );
}

/** A field label; required fields get a visual marker (the control itself is `required`). */
function FieldLabel({
  htmlFor,
  label,
  required,
}: {
  htmlFor: string;
  label: string;
  required?: boolean;
}) {
  return (
    <Label htmlFor={htmlFor} className="text-xs font-medium">
      {label}
      {required && (
        <span aria-hidden className="ml-0.5 text-destructive">
          *
        </span>
      )}
    </Label>
  );
}

function Help({ id, text }: { id: string; text: string | undefined }) {
  if (!text) return null;
  return (
    <p id={id} className="text-xs text-muted-foreground">
      {text}
    </p>
  );
}

function Ports({ title, ports }: { title: string; ports: PortField[] | undefined }) {
  return (
    <div>
      <h4 className="mb-1 text-xs font-medium">{title}</h4>
      <ul aria-label={title} className="flex flex-wrap gap-1 text-xs">
        {(ports ?? []).length === 0 && <li className="text-muted-foreground">None</li>}
        {(ports ?? []).map((port) => (
          <li key={port.name} className="rounded-md border bg-muted/50 px-1.5 py-0.5">
            <code className="font-medium">{port.name}</code>
            <span className="text-muted-foreground">: {port.type}</span>
            {port.required === false && <span className="text-muted-foreground"> (optional)</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** A dropdown of MY usable connections: the account is shown, the id stays behind it. */
function ConnectionSelect({
  id,
  value,
  connections,
  onChange,
}: {
  id: string;
  value: string;
  connections: Connection[];
  onChange: (value: string) => void;
}) {
  const usable = connections.filter((c) => c.status === "active" && c.mine);
  const known = usable.some((c) => c.id === value);
  return (
    <>
      <select
        id={id}
        className={SELECT}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      >
        <option value="">None</option>
        {value !== "" && !known && (
          <option value={value}>Unavailable connection (not yours, expired or disconnected)</option>
        )}
        {usable.map((connection) => (
          <option key={connection.id} value={connection.id}>
            {connection.external_account_id} ({connection.provider})
          </option>
        ))}
      </select>
      {usable.length === 0 && (
        <p className="text-xs text-muted-foreground">
          You have no connected account yet.{" "}
          <a href="/settings/connections" className="underline">
            Connect Gmail
          </a>
        </p>
      )}
    </>
  );
}

function FieldControl({
  field,
  id,
  value,
  onChange,
  connections,
  describedBy,
}: {
  field: ConfigField;
  id: string;
  value: string;
  onChange: (value: string) => void;
  connections?: Connection[];
  describedBy?: string | undefined;
}) {
  if (field.kind === "connection" && connections !== undefined) {
    return <ConnectionSelect id={id} value={value} connections={connections} onChange={onChange} />;
  }
  if (field.kind === "number") {
    return (
      <Input
        id={id}
        type="number"
        aria-describedby={describedBy}
        required={field.required}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      />
    );
  }
  if (field.kind === "select") {
    return (
      <select
        id={id}
        className={SELECT}
        aria-describedby={describedBy}
        required={field.required}
        value={value}
        onChange={(event) => {
          onChange(event.target.value);
        }}
      >
        {field.options?.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    );
  }
  const Control = field.kind === "textarea" ? Textarea : Input; // "connection" without a list: text
  return (
    <Control
      id={id}
      aria-describedby={describedBy}
      required={field.required}
      value={value}
      onChange={(event) => {
        onChange(event.target.value);
      }}
    />
  );
}

/** A JSON object field: committed on blur, and only when it parses to an object. */
function JsonField({
  id,
  value,
  onCommit,
  describedBy,
}: {
  id: string;
  value: unknown;
  onCommit: (value: Record<string, unknown>) => void;
  describedBy?: string | undefined;
}) {
  const [text, setText] = useState(JSON.stringify(value ?? {}, null, 2));
  const [error, setError] = useState<string | null>(null);
  return (
    <>
      <Textarea
        id={id}
        aria-describedby={describedBy}
        className="font-mono text-xs"
        rows={6}
        value={text}
        onChange={(event) => {
          setText(event.target.value);
        }}
        onBlur={() => {
          try {
            const parsed: unknown = JSON.parse(text);
            if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed))
              throw new Error("not an object");
            setError(null);
            onCommit(parsed as Record<string, unknown>);
          } catch {
            setError('Not valid JSON: it must be an object like {"key": "value"}.');
          }
        }}
      />
      {error && (
        <p role="alert" className="text-xs text-destructive">
          {error}
        </p>
      )}
    </>
  );
}

export function ConfigPanel({
  node,
  onConfigChange,
  onRename,
  onDelete,
  onUpgrade,
  onEdit,
  edges,
  connections,
  aiFill,
}: ConfigPanelProps) {
  if (!node) {
    return (
      <aside
        aria-label="Node configuration"
        className="flex w-80 shrink-0 flex-col items-center justify-center gap-3 border-l bg-card p-6 text-center"
      >
        <span
          aria-hidden
          className="inline-flex size-10 items-center justify-center rounded-full bg-muted text-muted-foreground"
        >
          <MousePointerClick className="size-5" />
        </span>
        <p className="text-sm font-medium">Select a node to configure it</p>
        <p className="text-xs text-muted-foreground">
          Click any step on the canvas to see and change its settings here.
        </p>
      </aside>
    );
  }
  const config = node.config as Record<string, unknown>;
  const fields = configFieldsFor(node.type);
  const fieldId = (key: string) => `${node.id}-${key}`;

  return (
    <aside
      aria-label="Node configuration"
      className="flex w-80 shrink-0 flex-col overflow-y-auto border-l bg-card"
    >
      <div className="flex items-start gap-3 px-4 pt-4 pb-3">
        <NodeIcon type={node.type} />
        <div className="min-w-0">
          <h2 className="truncate text-sm font-semibold">{specFor(node.type).label}</h2>
          <p className="text-xs text-muted-foreground">{specFor(node.type).description}</p>
          <p className="mt-0.5 truncate text-[11px] text-muted-foreground">
            <code>{node.type}</code> · id <code>{node.id}</code>
          </p>
        </div>
      </div>

      {aiFill && !aiFill.readOnly && fields.length > 0 && (
        <div className="px-4 pb-3">
          <AiFillBox
            key={node.id}
            organizationId={aiFill.organizationId}
            node={node}
            graph={aiFill.graph}
            onApply={(suggested) => {
              onConfigChange(node.id, suggested);
            }}
          />
        </div>
      )}

      {node.type === "agent.llm" && (
        <div
          role="note"
          className="mx-4 mb-3 space-y-2 rounded-md border border-amber-500/50 bg-amber-500/10 p-3 text-xs"
        >
          <p>
            <strong>Deprecated.</strong> The LLM agent node has an inline prompt and cannot use
            tools. Upgrade it to an Agent; existing workflow versions keep running unchanged.
          </p>
          {onUpgrade && (
            <Button
              type="button"
              size="sm"
              onClick={() => {
                onUpgrade(node.id);
              }}
            >
              Upgrade to Agent
            </Button>
          )}
        </div>
      )}

      <Section title="Settings">
        <div className="space-y-1.5">
          <FieldLabel htmlFor={fieldId("label")} label="Label" />
          <Input
            id={fieldId("label")}
            aria-describedby={fieldId("label-help")}
            value={node.metadata.label}
            onChange={(event) => {
              onRename(node.id, event.target.value);
            }}
          />
          <Help
            id={fieldId("label-help")}
            text="The name shown on the canvas and in run history."
          />
        </div>

        {fields.length === 0 && (
          <p className="text-sm text-muted-foreground">This node has no settings.</p>
        )}
        {fields
          .filter(
            (f) =>
              !(node.type === "condition.branch" && "cases" in config && f.key === "expression"),
          )
          .map((field) => {
            const raw = config[field.key];
            if (field.kind === "json") {
              // Keyed by the value too: an applied suggestion or an undo re-seeds the text box.
              return (
                <div
                  key={`${node.id}-${field.key}-${JSON.stringify(raw ?? {})}`}
                  className="space-y-1.5"
                >
                  <FieldLabel
                    htmlFor={fieldId(field.key)}
                    label={field.label}
                    required={field.required}
                  />
                  <JsonField
                    id={fieldId(field.key)}
                    describedBy={field.help ? fieldId(`${field.key}-help`) : undefined}
                    value={raw}
                    onCommit={(value) => {
                      onConfigChange(node.id, { [field.key]: value });
                    }}
                  />
                  <Help id={fieldId(`${field.key}-help`)} text={field.help} />
                </div>
              );
            }
            return (
              <div key={field.key} className="space-y-1.5">
                <FieldLabel
                  htmlFor={fieldId(field.key)}
                  label={field.label}
                  required={field.required}
                />
                <FieldControl
                  field={field}
                  describedBy={field.help ? fieldId(`${field.key}-help`) : undefined}
                  {...(connections ? { connections } : {})}
                  id={fieldId(field.key)}
                  value={typeof raw === "string" || typeof raw === "number" ? String(raw) : ""}
                  onChange={(value) => {
                    onConfigChange(node.id, {
                      [field.key]:
                        field.kind === "number" ? (value === "" ? "" : Number(value)) : value,
                    });
                  }}
                />
                <Help id={fieldId(`${field.key}-help`)} text={field.help} />
              </div>
            );
          })}
      </Section>

      {onEdit && node.type === "condition.branch" && (
        <Section title="Branch paths">
          <BranchEditor node={node} onEdit={onEdit} />
        </Section>
      )}
      {onEdit && node.type === "control.join" && (
        <Section title="Incoming paths">
          <JoinEdges node={node} edges={edges ?? []} onEdit={onEdit} />
        </Section>
      )}
      {onEdit && node.type === "control.for_each" && (
        <Section title="Loop body">
          <ForEachBodyEditor node={node} onEdit={onEdit} />
        </Section>
      )}

      <Section title="Data">
        <p className="text-xs text-muted-foreground">
          What this step receives and what later steps can use from it.
        </p>
        <Ports title="Inputs" ports={node.inputs} />
        <Ports title="Outputs" ports={node.outputs} />
      </Section>

      <div className="mt-auto border-t px-4 py-3">
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="w-full border-destructive/40 text-destructive hover:bg-destructive/10 hover:text-destructive"
          onClick={() => {
            onDelete(node.id);
          }}
        >
          <Trash2 aria-hidden />
          Delete node
        </Button>
      </div>
    </aside>
  );
}
