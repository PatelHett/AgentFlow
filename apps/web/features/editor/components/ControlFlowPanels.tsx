"use client";

import type { WorkflowGraph } from "@agentflow/workflow-schema";
import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

import { branchCases, configFieldsFor, specFor, type WorkflowNode } from "../model/catalog";
import {
  MAX_BODY_NODES,
  addBodyNode,
  addBranchCase,
  bodyNodeTypes,
  chainOrder,
  convertBranchToCases,
  moveBodyNode,
  moveBranchCase,
  removeBodyNode,
  removeBranchCase,
  renameBranchCase,
  setBranchCaseExpression,
  setEdgeOptional,
  setForEachBody,
  updateBodyNodeConfig,
  type EditorState,
} from "../model/editorState";

export type EditFn = (change: (state: EditorState) => EditorState) => void;
type Edge = NonNullable<WorkflowGraph["edges"]>[number];

/** The panels sit inside a titled ConfigPanel section, so they need no frame of their own. */
const SECTION = "space-y-3";
const CARD = "space-y-1.5 rounded-lg border bg-muted/30 p-2.5";

/** Branch (ADR-024): ordered cases, first true wins, `else` is the mandatory fallback path. */
export function BranchEditor({ node, onEdit }: { node: WorkflowNode; onEdit: EditFn }) {
  const cases = branchCases(node.config);
  if (cases === null) {
    return (
      <div className={SECTION}>
        <p className="text-xs text-muted-foreground">
          Two-way Branch: edges leave through <code>true</code> and <code>false</code>.
        </p>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => {
            onEdit((s) => convertBranchToCases(s, node.id));
          }}
        >
          Use ordered cases
        </Button>
      </div>
    );
  }
  return (
    <div className={SECTION} aria-label="Branch cases" role="group">
      <p className="text-xs text-muted-foreground">
        Cases run top to bottom; the first true one is chosen, otherwise <code>else</code>. Every
        Branch needs an <code>else</code> edge. A condition must be true or false, not a value.
      </p>
      <ol className="space-y-2">
        {cases.map((c, index) => (
          <li key={index} className={CARD}>
            <Label htmlFor={`${node.id}-case-${String(index)}-name`}>Case {index + 1} name</Label>
            <Input
              id={`${node.id}-case-${String(index)}-name`}
              value={c.name}
              onChange={(event) => {
                onEdit((s) => renameBranchCase(s, node.id, index, event.target.value));
              }}
            />
            <Label htmlFor={`${node.id}-case-${String(index)}-expr`}>Condition</Label>
            <Textarea
              id={`${node.id}-case-${String(index)}-expr`}
              value={c.expression}
              onChange={(event) => {
                onEdit((s) => setBranchCaseExpression(s, node.id, index, event.target.value));
              }}
            />
            <div className="flex justify-end gap-1 pt-1">
              <Button
                type="button"
                size="sm"
                variant="outline"
                aria-label={`Move case ${c.name} up`}
                disabled={index === 0}
                onClick={() => {
                  onEdit((s) => moveBranchCase(s, node.id, index, -1));
                }}
              >
                <ArrowUp aria-hidden />
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                aria-label={`Move case ${c.name} down`}
                disabled={index === cases.length - 1}
                onClick={() => {
                  onEdit((s) => moveBranchCase(s, node.id, index, 1));
                }}
              >
                <ArrowDown aria-hidden />
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                aria-label={`Remove case ${c.name}`}
                onClick={() => {
                  onEdit((s) => removeBranchCase(s, node.id, index));
                }}
              >
                <Trash2 aria-hidden />
              </Button>
            </div>
          </li>
        ))}
      </ol>
      <p className="text-xs">
        <code>else</code>: taken when no case is true
      </p>
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={cases.length >= 10}
        onClick={() => {
          onEdit((s) => addBranchCase(s, node.id));
        }}
      >
        <Plus aria-hidden />
        Add case
      </Button>
    </div>
  );
}

/** Join (ADR-024): which incoming paths are optional (matters for the `optional` policy). */
export function JoinEdges({
  node,
  edges,
  onEdit,
}: {
  node: WorkflowNode;
  edges: Edge[];
  onEdit: EditFn;
}) {
  const incoming = edges.filter((e) => e.target === node.id);
  const policy = (node.config as { policy?: string }).policy ?? "all";
  return (
    <div className={SECTION} role="group" aria-label="Join paths">
      <p className="text-xs text-muted-foreground">
        A Join needs at least two incoming paths from one fan-out. Policy <code>{policy}</code>.
      </p>
      {incoming.length === 0 && <p className="text-xs">No incoming edges yet.</p>}
      <ul className="space-y-1 text-xs">
        {incoming.map((edge) => (
          <li key={edge.id} className="flex items-center gap-2">
            <input
              id={`${edge.id}-optional`}
              type="checkbox"
              checked={edge.optional === true}
              disabled={policy !== "optional"}
              onChange={(event) => {
                onEdit((s) => setEdgeOptional(s, edge.id, event.target.checked));
              }}
            />
            <Label htmlFor={`${edge.id}-optional`}>{edge.source}: optional path</Label>
          </li>
        ))}
      </ul>
    </div>
  );
}

type BodyNode = Extract<
  WorkflowNode,
  { type: "control.for_each" }
>["config"]["body"]["nodes"][number];

/** For-Each (ADR-024): the body is edited as an ordered chain (one entry, one exit, at most 20
 * nodes). A body that is a general sub-graph can be edited as JSON. */
export function ForEachBodyEditor({ node, onEdit }: { node: WorkflowNode; onEdit: EditFn }) {
  const [adding, setAdding] = useState<string>("action.transform");
  const [json, setJson] = useState<string | null>(null);
  const [jsonError, setJsonError] = useState<string | null>(null);
  if (node.type !== "control.for_each") return null;
  const body = node.config.body;
  const order = chainOrder(body);
  const byId = new Map<string, BodyNode>(body.nodes.map((n) => [n.id, n]));

  if (order === null) {
    return (
      <div className={SECTION} role="group" aria-label="For-Each body">
        <p className="text-xs text-muted-foreground">
          This body is not a simple chain ({body.nodes.length} nodes). Edit it as JSON.
        </p>
        <Textarea
          aria-label="Body JSON"
          value={json ?? JSON.stringify(body, null, 2)}
          onChange={(event) => {
            setJson(event.target.value);
            setJsonError(null);
          }}
          onBlur={() => {
            if (json === null) return;
            try {
              const parsed = JSON.parse(json) as typeof body;
              onEdit((s) => setForEachBody(s, node.id, parsed));
              setJson(null);
            } catch {
              setJsonError("Not valid JSON");
            }
          }}
        />
        {jsonError && <p className="text-xs text-destructive">{jsonError}</p>}
      </div>
    );
  }

  return (
    <div className={SECTION} role="group" aria-label="For-Each body">
      <p className="text-xs text-muted-foreground">
        The body runs once per item, in this order. Use <code>{"{{ item.<field> }}"}</code> inside
        it. {body.nodes.length} of {MAX_BODY_NODES} nodes.
      </p>
      <ol className="space-y-2">
        {order.map((id, index) => {
          const bodyNode = byId.get(id);
          if (bodyNode === undefined) return null;
          const config = bodyNode.config as Record<string, unknown>;
          return (
            <li key={id} className={CARD}>
              <p className="text-xs font-medium">
                {index + 1}. {specFor(bodyNode.type).label} <code>{id}</code>
              </p>
              {configFieldsFor(bodyNode.type)
                .filter((f) => f.kind !== "select" && f.kind !== "number")
                .map((field) => (
                  <div key={field.key} className="space-y-1">
                    <Label htmlFor={`${id}-${field.key}`}>{field.label}</Label>
                    <Input
                      id={`${id}-${field.key}`}
                      value={
                        typeof config[field.key] === "string" ? (config[field.key] as string) : ""
                      }
                      onChange={(event) => {
                        onEdit((s) =>
                          updateBodyNodeConfig(s, node.id, id, { [field.key]: event.target.value }),
                        );
                      }}
                    />
                  </div>
                ))}
              <div className="flex justify-end gap-1 pt-1">
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  aria-label={`Move ${id} up`}
                  disabled={index === 0}
                  onClick={() => {
                    onEdit((s) => moveBodyNode(s, node.id, id, -1));
                  }}
                >
                  <ArrowUp aria-hidden />
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  aria-label={`Move ${id} down`}
                  disabled={index === order.length - 1}
                  onClick={() => {
                    onEdit((s) => moveBodyNode(s, node.id, id, 1));
                  }}
                >
                  <ArrowDown aria-hidden />
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  aria-label={`Remove ${id}`}
                  onClick={() => {
                    onEdit((s) => removeBodyNode(s, node.id, id));
                  }}
                >
                  <Trash2 aria-hidden />
                </Button>
              </div>
            </li>
          );
        })}
      </ol>
      <div className="flex items-center gap-2">
        <select
          aria-label="Body node type"
          className="select-field min-w-0 flex-1"
          value={adding}
          onChange={(event) => {
            setAdding(event.target.value);
          }}
        >
          {bodyNodeTypes().map((type) => (
            <option key={type} value={type}>
              {specFor(type).label}
            </option>
          ))}
        </select>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={body.nodes.length >= MAX_BODY_NODES}
          onClick={() => {
            onEdit((s) => addBodyNode(s, node.id, adding as Parameters<typeof addBodyNode>[2]));
          }}
        >
          <Plus aria-hidden />
          Add to body
        </Button>
      </div>
    </div>
  );
}
