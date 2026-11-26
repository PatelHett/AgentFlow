"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";

import { BundleApiError, type BundlesApi } from "./api";

function reason(error: unknown): string {
  if (error instanceof BundleApiError) {
    if (error.code === "export_contains_secret")
      return "Not exported: a value looks like a secret. Remove it from the workflow first.";
    if (error.code === "bundle_limit_exceeded")
      return "Not exported: the workflow is over the Bundle limits (100 Nodes, 20 Agents).";
    if (error.status === 403) return "Only Editors and above can export.";
  }
  return "The export failed.";
}

/** Saves the latest Workflow Version as a Bundle file (ADR-030): no Connections, secrets or ids. */
export function ExportButton({
  organizationId,
  workflowId,
  name,
  api,
}: {
  organizationId: string;
  workflowId: string;
  name: string;
  api: BundlesApi;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const onClick = async () => {
    setBusy(true);
    setError("");
    try {
      const bundle = await api.exportWorkflow(organizationId, workflowId);
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `${name.replace(/[^A-Za-z0-9_-]+/g, "-").toLowerCase()}.bundle.json`;
      link.click();
      URL.revokeObjectURL(url);
    } catch (caught) {
      setError(reason(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <span className="inline-flex flex-col items-end gap-1">
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={busy}
        aria-label={`Export ${name}`}
        onClick={() => {
          void onClick();
        }}
      >
        Export
      </Button>
      {error && (
        <span role="alert" className="text-xs text-destructive">
          {error}
        </span>
      )}
    </span>
  );
}
