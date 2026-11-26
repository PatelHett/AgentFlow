/* GENERATED from workflow_schema/ports.py by `python -m workflow_schema.generate`. */
/* Do not edit. */
import type { DataType } from "./workflow";

export interface PortContractField {
  name: string;
  type: DataType;
  required: boolean;
}

export interface PortContract {
  inputs: PortContractField[];
  outputs: PortContractField[];
}

export const PORT_CONTRACTS = {
  "trigger.manual": { inputs: [], outputs: [{ name: "payload", type: "object", required: true }] },
  "trigger.schedule": { inputs: [], outputs: [{ name: "payload", type: "object", required: true }] },
  "trigger.webhook": { inputs: [], outputs: [{ name: "payload", type: "object", required: true }] },
  "action.http": { inputs: [{ name: "payload", type: "any", required: true }], outputs: [{ name: "payload", type: "any", required: true }] },
  "action.tool": { inputs: [{ name: "payload", type: "any", required: true }], outputs: [{ name: "payload", type: "any", required: true }] },
  "action.transform": { inputs: [{ name: "payload", type: "any", required: true }], outputs: [{ name: "payload", type: "any", required: true }] },
  "approval.human": { inputs: [{ name: "payload", type: "any", required: true }], outputs: [{ name: "payload", type: "boolean", required: true }] },
  "condition.branch": { inputs: [{ name: "payload", type: "any", required: true }], outputs: [{ name: "payload", type: "any", required: true }] },
  "agent.llm": { inputs: [{ name: "payload", type: "any", required: true }], outputs: [{ name: "payload", type: "string", required: true }] },
  "agent.run": { inputs: [{ name: "payload", type: "any", required: true }], outputs: [{ name: "payload", type: "any", required: true }] },
  "control.join": { inputs: [{ name: "payload", type: "any", required: true }], outputs: [{ name: "payload", type: "object", required: true }] },
  "control.for_each": { inputs: [{ name: "payload", type: "any", required: true }], outputs: [{ name: "payload", type: "object", required: true }] },
  "output": { inputs: [{ name: "payload", type: "any", required: true }], outputs: [] },
} as const satisfies Record<string, PortContract>;
