"use client";

import type { ValidationReport, WorkflowGraph } from "@agentflow/workflow-schema";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  ApiError,
  apiFetch,
  getLatestVersion,
  getWorkflow,
  listTools,
  saveVersion,
  validateDefinition,
} from "@/lib/apiClient";

import { Canvas } from "./components/Canvas";
import { connectionsApi, type Connection } from "@/features/connections/api";

import { DeleteWorkflow } from "@/features/workflows/DeleteWorkflow";

import { AssistantPanel } from "./assistant/AssistantPanel";
import { prepareProposalGraph } from "./assistant/proposalGraph";
import { ConfigPanel } from "./components/ConfigPanel";
import { NodePalette } from "./components/NodePalette";
import { useEditorShortcuts } from "./components/shortcuts";
import { Toolbar } from "./components/Toolbar";
import { ValidationResults } from "./components/ValidationResults";
import type { NodeType, Position } from "./model/catalog";
import { AGENT_PRESETS, buildPresetNode, presetsFromTools, type Preset } from "./model/presets";
import {
  addBuiltNode,
  addNode,
  autoLayout,
  canRedo,
  canUndo,
  commitMove,
  connect,
  createEditorState,
  isDirty,
  legacyLlmNodes,
  markSaved,
  previewMove,
  redo,
  removeEdges,
  removeNodes,
  renameNode,
  replaceDocument,
  selectEdge,
  selectNode,
  setViewport,
  undo,
  updateNodeConfig,
  upgradeLlmNode,
  upgradeLlmNodes,
  type EditorState,
} from "./model/editorState";
import { loadWorkflowGraph, serializeWorkflow, toCanonicalGraph } from "./model/serialization";
import { EditorTabs, panelId, tabId, type EditorTab } from "./runs/EditorTabs";
import { WorkflowRuns } from "./runs/WorkflowRuns";
import { VersionsPanel } from "./versions/VersionsPanel";

interface Loaded {
  title: string;
  version: number | null;
  state: EditorState;
}

type LoadState =
  | { status: "loading" }
  | {
      status: "error";
      message: string;
      details?: string[];
      /** A saved version that cannot be opened: the owner may start over on top of it. */
      startOver?: Loaded;
    }
  | { status: "ready"; loaded: Loaded };

/**
 * What the editor needs from the Agents feature (ADR-020). Absent until Agents exist: the built-in
 * Agent presets stay disabled and the agent.llm upgrade button is not shown.
 */
export interface AgentGateway {
  /** Copy the built-in Agent into the organization on first use; returns an Agent Version id. */
  ensureBuiltinAgent: (presetId: string) => Promise<string>;
  /** Create an Agent from an inline prompt (agent.llm upgrade); returns its Agent Version id. */
  createAgentFromPrompt: (prompt: string, model: string | null) => Promise<string>;
}

export function EditorScreen({
  organizationId,
  workflowId,
  agents,
  openAssistant = false,
}: {
  organizationId: string;
  workflowId: string;
  agents?: AgentGateway;
  /** Start with the AI assistant open (the "Build with AI" entry point). */
  openAssistant?: boolean;
}) {
  const router = useRouter();
  const [load, setLoad] = useState<LoadState>({ status: "loading" });

  useEffect(() => {
    const guard = { cancelled: false };
    void (async () => {
      try {
        const [workflow, latest] = await Promise.all([
          getWorkflow(organizationId, workflowId),
          getLatestVersion(organizationId, workflowId),
        ]);
        if (guard.cancelled) return;
        if (latest === null) {
          const empty = { schema_version: "1.0" as const, nodes: [], edges: [] };
          setLoad({
            status: "ready",
            loaded: { title: workflow.name, version: null, state: createEditorState(empty) },
          });
          return;
        }
        const parsed = loadWorkflowGraph(latest.definition);
        if (!parsed.ok) {
          setLoad({
            status: "error",
            message: `Version ${String(latest.version_number)} of this workflow was saved in an older format that the editor can no longer open.`,
            details: parsed.errors,
            startOver: {
              title: workflow.name,
              version: latest.version_number,
              state: createEditorState({ schema_version: "1.0", nodes: [], edges: [] }),
            },
          });
          return;
        }
        setLoad({
          status: "ready",
          loaded: {
            title: workflow.name,
            version: latest.version_number,
            state: createEditorState(parsed.graph),
          },
        });
      } catch (error) {
        if (guard.cancelled) return;
        if (error instanceof ApiError && error.status === 401) {
          router.replace("/login");
          return;
        }
        const missing = error instanceof ApiError && error.status === 404;
        setLoad({
          status: "error",
          message: missing ? "Workflow not found." : "The workflow could not be loaded.",
        });
      }
    })();
    return () => {
      guard.cancelled = true;
    };
  }, [organizationId, workflowId, router]);

  if (load.status === "loading") {
    return <p className="p-6 text-sm text-muted-foreground">Loading workflow…</p>;
  }
  if (load.status === "error") {
    const { startOver } = load;
    return (
      <main className="mx-auto max-w-xl p-6">
        <div role="alert" className="space-y-4 rounded-lg border bg-card p-6 text-sm shadow-sm">
          <h1 className="text-lg font-semibold">This workflow cannot be opened</h1>
          <p>{load.message}</p>
          {startOver && (
            <p className="text-muted-foreground">
              Start over opens an empty canvas. Nothing is lost: when you save, your work becomes
              version {String((startOver.version ?? 0) + 1)} and the old version stays in the
              history.
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            {startOver && (
              <Button
                onClick={() => {
                  setLoad({ status: "ready", loaded: startOver });
                }}
              >
                Start over
              </Button>
            )}
            <Button variant="outline" asChild>
              <Link href="/workflows">Back to workflows</Link>
            </Button>
          </div>
          <DeleteWorkflow organizationId={organizationId} workflowId={workflowId} />
          {load.details && load.details.length > 0 && (
            <details className="text-xs text-muted-foreground">
              <summary className="cursor-pointer">Technical details</summary>
              {load.details.map((detail) => (
                <p key={detail} className="mt-1 font-mono">
                  {detail}
                </p>
              ))}
            </details>
          )}
        </div>
      </main>
    );
  }
  return (
    <Editor
      organizationId={organizationId}
      workflowId={workflowId}
      initial={load.loaded}
      openAssistant={openAssistant}
      {...(agents ? { agents } : {})}
      onUnauthorized={() => {
        router.replace("/login");
      }}
    />
  );
}

function Editor({
  organizationId,
  workflowId,
  initial,
  agents,
  onUnauthorized,
  openAssistant,
}: {
  organizationId: string;
  workflowId: string;
  initial: Loaded;
  openAssistant: boolean;
  agents?: AgentGateway;
  onUnauthorized: () => void;
}) {
  const router = useRouter();
  const [state, setState] = useState<EditorState>(initial.state);
  const [version, setVersion] = useState<number | null>(initial.version);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [problem, setProblem] = useState<string[]>([]);
  const [report, setReport] = useState<ValidationReport | null>(null);
  const [assistantOpen, setAssistantOpen] = useState(openAssistant);
  const [focus, setFocus] = useState<{ nodeId: string; seq: number } | null>(null);
  const [tab, setTab] = useState<EditorTab>("editor");

  const [presets, setPresets] = useState<Preset[]>([]);
  const [connections, setConnections] = useState<Connection[] | undefined>(undefined);

  useEffect(() => {
    const guard = { cancelled: false };
    void (async () => {
      try {
        const mine = await connectionsApi.mine(organizationId);
        if (!guard.cancelled && Array.isArray(mine)) setConnections(mine);
      } catch {
        // Without the list a Connection field stays a plain text box: editing still works.
      }
    })();
    return () => {
      guard.cancelled = true;
    };
  }, [organizationId]);

  useEffect(() => {
    const guard = { cancelled: false };
    void (async () => {
      try {
        const tools = await listTools(organizationId);
        if (!guard.cancelled && Array.isArray(tools)) {
          setPresets([...presetsFromTools(tools), ...AGENT_PRESETS]);
        }
      } catch {
        // Presets are a convenience: without the catalogue the plain palette still works.
      }
    })();
    return () => {
      guard.cancelled = true;
    };
  }, [organizationId]);

  // The notice is a toast: it goes away on its own.
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => {
      setNotice("");
    }, 6000);
    return () => {
      clearTimeout(timer);
    };
  }, [notice]);

  const dirty = isDirty(state);
  const selectedNode = useMemo(
    () => state.document.graph.nodes.find((n) => n.id === state.view.selectedNodeId) ?? null,
    [state.document.graph.nodes, state.view.selectedNodeId],
  );
  const issueCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const issue of report?.issues ?? []) {
      if (issue.node_id) counts[issue.node_id] = (counts[issue.node_id] ?? 0) + 1;
    }
    return counts;
  }, [report]);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
    };
  }, [dirty]);

  const edit = useCallback((change: (s: EditorState) => EditorState) => {
    setReport(null);
    setProblem([]);
    setState(change);
  }, []);

  const fail = (error: unknown) => {
    if (error instanceof ApiError && error.status === 401) onUnauthorized();
    else if (error instanceof ApiError && error.status === 403) {
      setProblem(["You do not have permission to change this workflow."]);
    } else setProblem(["The request failed. Try again."]);
  };

  const serialize = () => {
    const result = serializeWorkflow(state);
    if (!result.ok) setProblem(result.errors);
    return result.ok ? result.graph : null;
  };

  const save = async (): Promise<boolean> => {
    const graph = serialize();
    if (!graph) return false;
    // The canvas stays editable while the request is in flight: only what was sent counts as saved.
    const sent = state.document.graph;
    setBusy(true);
    setProblem([]);
    try {
      const saved = await saveVersion(organizationId, workflowId, graph);
      setVersion(saved.version_number);
      setState((current) => markSaved(current, sent));
      setNotice(`Saved as version ${String(saved.version_number)}`);
      return true;
    } catch (error) {
      fail(error);
      return false;
    } finally {
      setBusy(false);
    }
  };

  const validate = async (): Promise<ValidationReport | null> => {
    const graph = serialize();
    if (!graph) return null;
    setBusy(true);
    setProblem([]);
    try {
      const result = await validateDefinition(organizationId, workflowId, graph);
      setReport(result);
      setNotice(result.valid ? "Validation passed" : "Validation found errors");
      return result;
    } catch (error) {
      fail(error);
      return null;
    } finally {
      setBusy(false);
    }
  };

  /** Publish = validate on the server, then save a new immutable version if there are no errors. */
  const publish = async () => {
    const result = await validate();
    if (!result) return;
    if (!result.valid) {
      setNotice("Publish blocked: fix the validation errors first");
      return;
    }
    if (await save()) setNotice("Published as a new immutable version");
  };

  /** Test = start one execution of the saved version and open it. */
  const runTest = async () => {
    setBusy(true);
    setProblem([]);
    try {
      const started = await apiFetch<{ id: string }>(
        `/organizations/${organizationId}/executions`,
        {
          method: "POST",
          body: JSON.stringify({ workflow_id: workflowId }),
        },
      );
      router.push(`/executions/${organizationId}/${started.id}`);
    } catch (error) {
      fail(error);
    } finally {
      setBusy(false);
    }
  };

  const deleteSelection = () => {
    const { selectedEdgeId, selectedNodeId } = state.view;
    if (selectedEdgeId) edit((s) => removeEdges(s, [selectedEdgeId]));
    else if (selectedNodeId) edit((s) => removeNodes(s, [selectedNodeId]));
  };

  const addAtViewportCenter = (type: NodeType) => {
    const { viewport } = state.view;
    const count = state.document.graph.nodes.length;
    edit((s) =>
      addNode(s, type, {
        x: Math.round((-viewport.x + 120) / viewport.zoom + (count % 5) * 24),
        y: Math.round((-viewport.y + 120) / viewport.zoom + (count % 5) * 24),
      }),
    );
  };

  const viewportPosition = (): Position => {
    const { viewport } = state.view;
    const count = state.document.graph.nodes.length;
    return {
      x: Math.round((-viewport.x + 120) / viewport.zoom + (count % 5) * 24),
      y: Math.round((-viewport.y + 120) / viewport.zoom + (count % 5) * 24),
    };
  };

  const addPreset = async (preset: Preset) => {
    const position = viewportPosition();
    let agentVersionId: string | undefined;
    if (preset.kind === "agent") {
      if (!agents) return;
      try {
        agentVersionId = await agents.ensureBuiltinAgent(preset.id);
      } catch {
        setProblem(["The built-in Agent could not be prepared. Try again."]);
        return;
      }
    }
    const prefix = preset.kind === "agent" ? "agent" : (preset.tool ?? "tool").replace(".", "_");
    edit((s) =>
      addBuiltNode(s, (id) => buildPresetNode(preset, id, position, agentVersionId), prefix),
    );
  };

  const upgrade = async (id: string) => {
    const node = state.document.graph.nodes.find((n) => n.id === id);
    if (!agents || node?.type !== "agent.llm") return;
    try {
      const versionId = await agents.createAgentFromPrompt(
        node.config.prompt,
        node.config.model ?? null,
      );
      edit((s) => upgradeLlmNode(s, id, versionId));
      setNotice("Upgraded to an Agent. Save to create a new workflow version.");
    } catch {
      setProblem(["The Agent could not be created. Try again."]);
    }
  };

  const legacy = useMemo(() => legacyLlmNodes(state.document.graph), [state.document.graph]);
  const [upgrading, setUpgrading] = useState(false);

  /** Upgrade all: one Agent per step, then ONE undoable edit for every step that succeeded. */
  const upgradeAll = async () => {
    if (!agents || legacy.length === 0) return;
    setUpgrading(true);
    setProblem([]);
    const results = await Promise.allSettled(
      legacy.map((n) => agents.createAgentFromPrompt(n.config.prompt, n.config.model ?? null)),
    );
    const created: Record<string, string> = {};
    const failed: string[] = [];
    results.forEach((result, i) => {
      const n = legacy[i];
      if (n === undefined) return;
      if (result.status === "fulfilled") created[n.id] = result.value;
      else failed.push(`"${n.metadata.label}" (${n.id}) could not be upgraded. Try again.`);
    });
    setUpgrading(false);
    const count = Object.keys(created).length;
    if (count > 0) {
      edit((s) => upgradeLlmNodes(s, created));
      setNotice(
        `Upgraded ${String(count)} ${count === 1 ? "step" : "steps"} to Agents. Undo to go back; Save to keep it.`,
      );
    }
    // After the edit: `edit` clears the problem list.
    if (failed.length > 0) setProblem(failed);
  };

  const restoreVersion = (graph: WorkflowGraph, versionNumber: number) => {
    edit((s) => replaceDocument(s, graph));
    setTab("editor");
    setNotice(
      `Version ${String(versionNumber)} loaded onto the canvas. Undo to go back; Save to make it a new version.`,
    );
  };

  const doUndo = () => {
    edit(undo);
  };
  const doRedo = () => {
    edit(redo);
  };
  const doLayout = () => {
    edit(autoLayout);
  };

  // The canvas stays mounted (hidden) on the Executions tab: only Save acts on what is not shown.
  const onCanvas = (action: () => void) => () => {
    if (tab === "editor") action();
  };
  useEditorShortcuts({
    onSave: () => {
      if (dirty && !busy) void save();
    },
    onUndo: onCanvas(doUndo),
    onRedo: onCanvas(doRedo),
    onDelete: onCanvas(deleteSelection),
    onAutoLayout: onCanvas(doLayout),
  });

  return (
    <div className="flex h-screen flex-col">
      <Toolbar
        trailing={
          <DeleteWorkflow organizationId={organizationId} workflowId={workflowId} compact />
        }
        title={initial.title}
        version={version}
        dirty={dirty}
        busy={busy}
        canUndo={canUndo(state)}
        canRedo={canRedo(state)}
        onSave={() => void save()}
        onValidate={() => void validate()}
        onPublish={() => void publish()}
        onUndo={doUndo}
        onRedo={doRedo}
        onAutoLayout={doLayout}
        onTest={() => void runTest()}
        assistantOpen={assistantOpen}
        onToggleAssistant={() => {
          setAssistantOpen((open) => !open);
        }}
      />
      <div
        aria-live="polite"
        data-testid="notice"
        className="pointer-events-none fixed bottom-6 left-1/2 z-50 -translate-x-1/2"
      >
        {notice && (
          <p className="rounded-lg bg-primary px-4 py-2 text-sm text-primary-foreground shadow-lg">
            {notice}
          </p>
        )}
      </div>
      {problem.length > 0 && (
        <div
          role="alert"
          className="border-b border-destructive/30 bg-destructive/10 px-4 py-2 text-sm text-destructive"
        >
          {problem.map((line) => (
            <p key={line}>{line}</p>
          ))}
        </div>
      )}
      <EditorTabs
        organizationId={organizationId}
        workflowId={workflowId}
        active={tab}
        onChange={setTab}
      />
      {tab === "versions" && (
        <div
          role="tabpanel"
          id={panelId("versions")}
          aria-labelledby={tabId("versions")}
          className="flex min-h-0 flex-1"
        >
          <VersionsPanel
            organizationId={organizationId}
            workflowId={workflowId}
            currentVersion={version}
            dirty={dirty}
            onRestore={restoreVersion}
          />
        </div>
      )}
      {tab === "executions" && (
        <div
          role="tabpanel"
          id={panelId("executions")}
          aria-labelledby={tabId("executions")}
          className="flex min-h-0 flex-1"
        >
          <WorkflowRuns organizationId={organizationId} workflowId={workflowId} />
        </div>
      )}
      <div
        role="tabpanel"
        id={panelId("editor")}
        aria-labelledby={tabId("editor")}
        hidden={tab !== "editor"}
        className={tab === "editor" ? "flex min-h-0 flex-1" : "hidden"}
      >
        <NodePalette
          onAdd={addAtViewportCenter}
          presets={presets}
          onAddPreset={(preset) => void addPreset(preset)}
          agentPresetsAvailable={agents !== undefined}
        />
        <main className="flex min-w-0 flex-1 flex-col" aria-label="Workflow canvas area">
          {agents && legacy.length > 0 && (
            <div
              role="status"
              aria-label="Steps using the old LLM agent type"
              className="flex items-center gap-3 border-b bg-amber-50 px-4 py-2 text-sm text-amber-900"
            >
              <p className="flex-1">
                {String(legacy.length)} {legacy.length === 1 ? "step uses" : "steps use"} the old
                LLM agent type. Upgrading makes each one an Agent you can reuse and test.
              </p>
              <Button size="sm" disabled={upgrading} onClick={() => void upgradeAll()}>
                {upgrading ? "Upgrading…" : "Upgrade all"}
              </Button>
            </div>
          )}
          <div className="min-h-0 flex-1" data-testid="canvas">
            <Canvas
              state={state}
              issueCounts={issueCounts}
              focus={focus}
              onDropNode={(type, position) => {
                edit((s) => addNode(s, type, position));
              }}
              onConnect={(connection) => {
                const result = connect(state, connection);
                if (result.ok) edit(() => result.state);
                else setNotice(result.reason);
              }}
              onPreviewMove={(positions: Record<string, Position>) => {
                setState((s) => previewMove(s, positions));
              }}
              onCommitMove={() => {
                setState(commitMove);
              }}
              onSelectNode={(id) => {
                setState((s) => selectNode(s, id));
              }}
              onSelectEdge={(id) => {
                setState((s) => selectEdge(s, id));
              }}
              onViewportChange={(viewport) => {
                setState((s) => setViewport(s, viewport));
              }}
              onOpenAssistant={() => {
                setAssistantOpen(true);
              }}
            />
          </div>
          <ValidationResults
            report={report}
            nodes={state.document.graph.nodes}
            onSelectNode={(id) => {
              setState((s) => selectNode(s, id));
              setFocus((f) => ({ nodeId: id, seq: (f?.seq ?? 0) + 1 }));
            }}
            onDismiss={() => {
              setReport(null);
            }}
          />
        </main>
        <ConfigPanel
          node={selectedNode}
          onConfigChange={(id, patch) => {
            edit((s) => updateNodeConfig(s, id, patch));
          }}
          onRename={(id, label) => {
            edit((s) => renameNode(s, id, label));
          }}
          onDelete={(id) => {
            edit((s) => removeNodes(s, [id]));
          }}
          onEdit={edit}
          edges={state.document.graph.edges ?? []}
          aiFill={{ organizationId, graph: () => toCanonicalGraph(state) }}
          {...(connections ? { connections } : {})}
          {...(agents ? { onUpgrade: (id: string) => void upgrade(id) } : {})}
        />
        {/* Kept mounted while closed so the conversation survives closing the panel. */}
        <AssistantPanel
          hidden={!assistantOpen}
          organizationId={organizationId}
          currentGraph={state.document.graph.nodes.length > 0 ? toCanonicalGraph(state) : null}
          dirty={dirty}
          onApply={(graph) => {
            edit((s) => replaceDocument(s, prepareProposalGraph(graph)));
            setNotice("Proposal applied to the canvas. Undo to go back; Save to keep it.");
          }}
          onClose={() => {
            setAssistantOpen(false);
          }}
        />
      </div>
    </div>
  );
}
