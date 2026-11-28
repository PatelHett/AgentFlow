import type { PortField, WorkflowGraph } from "@agentflow/workflow-schema";
import { Trash2 } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

import { configFieldsFor, specFor, type ConfigField, type WorkflowNode } from "../model/catalog";
import type { Connection } from "@/features/connections/api";

import { AiFillBox } from "../fill/AiFillBox";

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

const CONTROL =
  "flex h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm shadow-sm";

function Ports({ title, ports }: { title: string; ports: PortField[] | undefined }) {
  return (
    <div>
      <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {title}
      </h3>
      <ul aria-label={title} className="space-y-0.5 text-xs">
        {(ports ?? []).length === 0 && <li className="text-muted-foreground">None</li>}
        {(ports ?? []).map((port) => (
          <li key={port.name}>
            <code>{port.name}</code>: {port.type}
            {port.required === false ? " (optional)" : ""}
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
        className={CONTROL}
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
}: {
  field: ConfigField;
  id: string;
  value: string;
  onChange: (value: string) => void;
  connections?: Connection[];
}) {
  if (field.kind === "connection" && connections !== undefined) {
    return <ConnectionSelect id={id} value={value} connections={connections} onChange={onChange} />;
  }
  if (field.kind === "number") {
    return (
      <Input
        id={id}
        type="number"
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
        className={CONTROL}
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
}: {
  id: string;
  value: unknown;
  onCommit: (value: Record<string, unknown>) => void;
}) {
  const [text, setText] = useState(JSON.stringify(value ?? {}, null, 2));
  const [error, setError] = useState<string | null>(null);
  return (
    <>
      <Textarea
        id={id}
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
      <aside aria-label="Node configuration" className="w-80 shrink-0 border-l bg-card p-4">
        <p className="text-sm text-muted-foreground">Select a node to edit its settings.</p>
      </aside>
    );
  }
  const config = node.config as Record<string, unknown>;
  const fields = configFieldsFor(node.type);
  const fieldId = (key: string) => `${node.id}-${key}`;

  return (
    <aside
      aria-label="Node configuration"
      className="flex w-80 shrink-0 flex-col gap-4 overflow-y-auto border-l bg-card p-4"
    >
      <div>
        <h2 className="text-sm font-semibold">{specFor(node.type).label}</h2>
        <p className="text-xs text-muted-foreground">
          <code>{node.type}</code> · id <code>{node.id}</code>
        </p>
      </div>

      {aiFill && !aiFill.readOnly && fields.length > 0 && (
        <AiFillBox
          key={node.id}
          organizationId={aiFill.organizationId}
          node={node}
          graph={aiFill.graph}
          onApply={(suggested) => {
            onConfigChange(node.id, suggested);
          }}
        />
      )}

      {node.type === "agent.llm" && (
        <div
          role="note"
          className="space-y-2 rounded-md border border-amber-500/50 bg-amber-500/10 p-3 text-xs"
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

      <div className="space-y-1.5">
        <Label htmlFor={fieldId("label")}>Label</Label>
        <Input
          id={fieldId("label")}
          value={node.metadata.label}
          onChange={(event) => {
            onRename(node.id, event.target.value);
          }}
        />
      </div>

      {fields.length === 0 && (
        <p className="text-sm text-muted-foreground">This node has no settings.</p>
      )}
      {fields
        .filter(
          (f) => !(node.type === "condition.branch" && "cases" in config && f.key === "expression"),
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
                <Label htmlFor={fieldId(field.key)}>{field.label}</Label>
                <JsonField
                  id={fieldId(field.key)}
                  value={raw}
                  onCommit={(value) => {
                    onConfigChange(node.id, { [field.key]: value });
                  }}
                />
                {field.help && <p className="text-xs text-muted-foreground">{field.help}</p>}
              </div>
            );
          }
          return (
            <div key={field.key} className="space-y-1.5">
              <Label htmlFor={fieldId(field.key)}>{field.label}</Label>
              <FieldControl
                field={field}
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
              {field.help && <p className="text-xs text-muted-foreground">{field.help}</p>}
            </div>
          );
        })}

      {onEdit && node.type === "condition.branch" && <BranchEditor node={node} onEdit={onEdit} />}
      {onEdit && node.type === "control.join" && (
        <JoinEdges node={node} edges={edges ?? []} onEdit={onEdit} />
      )}
      {onEdit && node.type === "control.for_each" && (
        <ForEachBodyEditor node={node} onEdit={onEdit} />
      )}

      <Ports title="Inputs" ports={node.inputs} />
      <Ports title="Outputs" ports={node.outputs} />

      <Button
        type="button"
        variant="destructive"
        size="sm"
        className="mt-auto"
        onClick={() => {
          onDelete(node.id);
        }}
      >
        <Trash2 aria-hidden />
        Delete node
      </Button>
    </aside>
  );
}
