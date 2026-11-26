/**
 * The editor's way to obtain Agent Versions (ADR-020): built-in Agent Presets are copied into the
 * organization on first use and published; an inline agent.llm prompt can be upgraded to an Agent.
 */

import type { AgentGateway } from "@/features/editor/EditorScreen";
import {
  createAgent,
  listAgents,
  listVersions,
  publishAgent,
  type AgentSettings,
} from "./agentApi";
import { newSettings } from "./model";

const BUILTIN: Record<string, { name: string; prompt: string }> = {
  "agent:summarizer": {
    name: "Summarizer",
    prompt:
      "Summarize the input text. Answer with a JSON object whose only field is `text`, " +
      "holding the summary.",
  },
  "agent:filter": {
    name: "Filter",
    prompt:
      "Keep only the items of the input list that match the task. Answer with a JSON object " +
      "whose only field is `items`, holding the kept items.",
  },
};

async function publishNew(organizationId: string, settings: AgentSettings, note: string) {
  const agent = await createAgent(organizationId, settings);
  const version = await publishAgent(organizationId, agent.id, note);
  return version.id;
}

export function createAgentGateway(organizationId: string): AgentGateway {
  return {
    async ensureBuiltinAgent(presetId) {
      const builtin = BUILTIN[presetId];
      if (!builtin) throw new Error(`Unknown built-in Agent ${presetId}`);
      const existing = (await listAgents(organizationId)).find(
        (agent) => agent.name === builtin.name && agent.latest_version !== null,
      );
      if (existing) {
        const [latest] = await listVersions(organizationId, existing.id);
        if (latest) return latest.id; // versions are listed newest first
      }
      return publishNew(
        organizationId,
        { ...newSettings(builtin.name), system_prompt: builtin.prompt },
        "Built-in Agent",
      );
    },
    async createAgentFromPrompt(prompt, model) {
      const name = `Agent from prompt ${new Date().toISOString().slice(0, 19)}`;
      return publishNew(
        organizationId,
        { ...newSettings(name), system_prompt: prompt, ...(model ? { model } : {}) },
        "Upgraded from an inline prompt",
      );
    },
  };
}
