# AgentFlow

AgentFlow lets an organization describe a business process as a graph of reusable steps, let AI agents carry out the judgement-heavy steps within strict limits, and run the result reliably on a schedule or on demand.

## Language

### Workflows

**Workflow**:
A directed acyclic graph of Nodes that describes one business process.
_Avoid_: Flow, pipeline, automation

**Workflow Version**:
An immutable saved snapshot of a Workflow. Every save creates one; Workflows have no Draft. Executions always run a specific Workflow Version.
_Avoid_: Revision, draft

**Node**:
One reusable step in a Workflow, with typed inputs and outputs.
_Avoid_: Block, action (as a general word)

**Trigger**:
What starts an Execution: a person, a schedule, or an incoming Webhook.
_Avoid_: Starter, event

**Output**:
The Node that names the result of an Execution.
_Avoid_: Result node, return node

**Execution**:
One run of a Workflow Version from start to a final state.
_Avoid_: Run, job

**Step**:
The record of one Node running during one Execution, including its attempts.
_Avoid_: Task

**Preset**:
A palette entry in the editor that adds a Node with its Tool and typed ports already filled in. It is not a separate kind of Node.
_Avoid_: Template (reserved for shareable Workflows), plugin

**Reference**:
A pure path to data produced by an upstream Node or the current For-Each item, used as a Tool argument or Agent input. It looks values up and never computes.
_Avoid_: Variable, binding

**Expression**:
A small whitelisted formula used by transform and Branch Nodes to compute or compare values. It is not code.
_Avoid_: Script, formula

**Timeline**:
The view of an Execution's Steps over time, with their state, duration and branch, parallel and For-Each structure.
_Avoid_: Run log, trace view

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
A reusable, organization-owned definition of an AI worker: its system prompt, the Tools it may use, and its limits. An Agent has one editable Draft and immutable Agent Versions.
_Avoid_: Bot, assistant

**Draft**:
The single editable working copy of an Agent. Changing it affects nothing that runs until it is published as an Agent Version. Only Agents have Drafts.
_Avoid_: Unsaved version, work in progress

**Agent Version**:
An immutable snapshot of an Agent, published from its Draft. Nodes reference Agent Versions, never the live Agent, and every Execution records the Agent Versions it ran with.
_Avoid_: Agent revision

**Playground**:
A test run of an Agent's Draft. Read-only Tools run for real; Sensitive Tools never run and are recorded as "would have called".
_Avoid_: Sandbox, preview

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

**Sensitive Tool**:
A Tool that sends, writes or deletes. It always requires an Approval, whatever the Agent's mode or prompt.
_Avoid_: Dangerous tool, privileged tool

**Grant**:
An organization's permission to use a Tool.
_Avoid_: Entitlement, license

**Connection**:
An authorized link to an external account, such as a Mailbox. A Gmail Connection is a Personal Connection.
_Avoid_: Integration account, credential

**Personal Connection**:
A Connection that belongs to the one person who connected it. Only that person's Executions can use it: the owner of a manual run, the creator of a Schedule or the creator of a Webhook. Admins and Owners can see that it exists and revoke it, never use or read it.
_Avoid_: Shared connection, team connection, Admin connection

**Acting User**:
The one person an Execution runs as, for deciding which Personal Connection it may use. A manual or Playground run: whoever started it. A scheduled run: the Schedule's creator. A Webhook run: the Webhook's creator.
_Avoid_: Run-as user, service account

**Google App**:
The one Google OAuth client (client ID, secret, public base URL) an Owner or Admin configures for the organization, so every member can connect their own Gmail. Its secret is write-only.
_Avoid_: Google credentials, Gmail integration

**Mailbox**:
A connected email account that Messages are read from. It is always someone's Personal Connection.
_Avoid_: Inbox account

**Message**:
An email in a Mailbox. Reading Messages means fetching the N newest, or the N newest unread.
_Avoid_: Mail, chat message

**Search Provider**:
The engine behind web search, replaceable without changing Workflows.
_Avoid_: Search engine (in code and docs)

**Private Data**:
Content from a Mailbox or Persistent Memory that must not be sent out of the platform by an Egress Tool.
_Avoid_: Confidential data, sensitive data

**Egress Tool**:
A Tool that sends data outside the platform, such as web search, web fetch or HTTP requests.
_Avoid_: Outbound tool, external tool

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

### Triggers

**Webhook**:
A public, signed endpoint that starts an Execution when an outside system calls it. Its payload is Untrusted Content.
_Avoid_: Callback, hook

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

### Operations

**Production Stack**:
The hardened Docker Compose deployment (`make up-prod`) that runs on one machine behind a TLS reverse proxy. It is the only supported way to run AgentFlow for real use.
_Avoid_: Prod environment, cluster

**Secret File**:
A file under `./secrets` that Docker mounts into a container at `/run/secrets`. It is the only way production receives a credential.
_Avoid_: Env secret, config value

**Backup Manifest**:
The per-table row counts and checksums stored next to a database backup, used to prove that a restore returned exactly the data that was backed up.
_Avoid_: Backup log, index
