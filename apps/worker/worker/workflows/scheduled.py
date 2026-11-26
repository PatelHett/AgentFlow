"""One scheduled fire (ADR-015): record it, then run it through the ADR-011 interpreter.

Temporal Schedules start this workflow at every occurrence; each fire gets its own workflow id
(schedule id + scheduled time). The workflow derives the execution id from that id, records the
``workflow_executions`` row (or the decision to drop a late run) in an activity and, if the run
executes, starts ``ExecutionWorkflow`` as a child under the usual ``execution-<id>`` workflow id.
Retries and replays derive the same execution id, so a fire never produces two runs.
"""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy, SearchAttributeKey, WorkflowIDReusePolicy
from temporalio.exceptions import ChildWorkflowError

with workflow.unsafe.imports_passed_through():
    from agentflow_execution import (
        SCHEDULED_WORKFLOW_NAME,
        WORKFLOW_NAME,
        ExecutionRequest,
        ExecutionResult,
        ExecutionStatus,
        ScheduledRunRequest,
        scheduled_execution_id,
        workflow_id_for,
    )
    from worker.activities import scheduled as acts
    from worker.messages import RecordedRun, RecordScheduledInput, ScheduledRunResult

STATE_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=1), maximum_interval=timedelta(seconds=30)
)
SCHEDULED_START_TIME = SearchAttributeKey.for_datetime("TemporalScheduledStartTime")


@workflow.defn(name=SCHEDULED_WORKFLOW_NAME)
class ScheduledRunWorkflow:
    @workflow.run
    async def run(self, request: ScheduledRunRequest) -> ScheduledRunResult:
        info = workflow.info()
        execution_id = scheduled_execution_id(info.workflow_id)
        # Temporal stamps the instant the run was due; fall back to the start time for a start
        # that did not come from a schedule.
        scheduled_for = info.typed_search_attributes.get(SCHEDULED_START_TIME) or info.start_time
        recorded: RecordedRun = await workflow.execute_activity(
            acts.RECORD_SCHEDULED,
            RecordScheduledInput(
                request=request,
                execution_id=execution_id,
                scheduled_for=scheduled_for,
                now=workflow.now(),
            ),
            result_type=RecordedRun,
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=STATE_RETRY,
        )
        if not recorded.run:
            return ScheduledRunResult(execution_id=execution_id, status=recorded.status, ran=False)
        try:
            result: ExecutionResult = await workflow.execute_child_workflow(
                WORKFLOW_NAME,
                ExecutionRequest(
                    organization_id=request.organization_id,
                    execution_id=execution_id,
                    workflow_id=request.workflow_id,
                    workflow_version_id=recorded.workflow_version_id,
                    trigger_type="schedule",
                    trigger_input=request.trigger_input,
                    timeout_seconds=request.timeout_seconds,
                    trace_id=recorded.trace_id,
                ),
                id=workflow_id_for(execution_id),
                id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
                result_type=ExecutionResult,
            )
        except ChildWorkflowError:
            # The interpreter already recorded the failure on the execution row.
            return ScheduledRunResult(
                execution_id=execution_id, status=ExecutionStatus.FAILED, ran=True
            )
        return ScheduledRunResult(execution_id=execution_id, status=result.status, ran=True)
