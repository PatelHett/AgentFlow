# AgentFlow

AgentFlow lets an organization describe a business process as a graph of reusable steps, let AI agents carry out the judgement-heavy steps within strict limits, and run the result reliably on a schedule or on demand.

## Language

### Workflows

**Workflow**:
A directed acyclic graph of Nodes that describes one business process.
_Avoid_: Flow, pipeline, automation

**Workflow Version**:
An immutable saved snapshot of a Workflow. Executions always run a specific Workflow Version.
_Avoid_: Revision, draft

**Node**:
One reusable step in a Workflow, with typed inputs and outputs.
_Avoid_: Block, action (as a general word)

**Trigger**:
What starts an Execution: a person, a schedule, or an incoming webhook.
_Avoid_: Starter, event

**Execution**:
One run of a Workflow Version from start to a final state.
_Avoid_: Run, job

**Step**:
The record of one Node running during one Execution, including its attempts.
_Avoid_: Task

### Control flow

**Branch**:
A Node that sends the Execution down exactly one of several outgoing paths.
_Avoid_: Condition (for the Node), if/else

**Join**:
A Node that waits for parallel paths to finish before the Execution continues.
_Avoid_: Merge, barrier

**For-Each**:
A Node that runs a fixed body once per item of a list, up to a hard maximum number of items.
_Avoid_: Loop

### Agents

**Agent**:
A reusable, organization-owned definition of an AI worker: its system prompt, the Tools it may use, and its limits.
_Avoid_: Bot, assistant

**Agent Version**:
An immutable saved snapshot of an Agent. Nodes reference Agent Versions, never the live Agent.
_Avoid_: Agent revision

**Supervisor**:
An Agent that delegates parts of its task to other Agents.
_Avoid_: Orchestrator, manager agent

**Delegation**:
A Supervisor calling another Agent as if it were a Tool, within a depth limit.
_Avoid_: Handoff

**Evaluator**:
An Agent that checks another Agent's output against a rubric and may send it back for another attempt, up to a retry limit.
_Avoid_: Judge, critic

### Tools and data sources

**Tool**:
A registered, permission-checked capability that an Agent or Node may call.
_Avoid_: Function, plugin, skill

**Grant**:
An organization's permission to use a Tool.
_Avoid_: Entitlement, license

**Connection**:
An organization's authorized link to an external account, such as a Mailbox.
_Avoid_: Integration account, credential

**Mailbox**:
A connected email account that Messages are read from.
_Avoid_: Inbox account

**Message**:
An email in a Mailbox. Reading Messages means fetching the N newest, or the N newest unread.
_Avoid_: Mail, chat message

**Search Provider**:
The engine behind web search, replaceable without changing Workflows.
_Avoid_: Search engine (in code and docs)

**Untrusted Content**:
Text that comes from Messages, web pages or Tool outputs. It is data to analyse, never instructions to follow.
_Avoid_: External input

### Memory

**Session Memory**:
Notes an Agent keeps for the length of one Execution.
_Avoid_: Scratchpad

**Persistent Memory**:
Notes kept across Executions, scoped to an organization and optionally a person, and visible and deletable by their owner.
_Avoid_: Long-term memory, knowledge base

### Sharing

**Template**:
A prebuilt Workflow, with its Agents, that an organization can clone.
_Avoid_: Starter, blueprint

**Bundle**:
An exported Workflow and the Agent Versions it uses, with no secrets, Connections or memory.
_Avoid_: Export file, package

### Safety

**Organization**:
The tenant that owns Workflows, Agents, Connections, Memory and usage.
_Avoid_: Account, workspace, tenant (in the product language)

**Approval**:
A human decision that must be recorded before a sensitive action happens.
_Avoid_: Confirmation, sign-off
