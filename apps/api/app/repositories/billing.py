"""Subscriptions and usage aggregation (ADR-017).

Usage is *derived* from the tables that already hold the facts (executions, steps with their
ADR-016 usage details, integration connections) instead of being kept in counters that could
drift. Decisions are serialized by locking the organization's subscription row.
"""

import datetime as dt
import uuid

from sqlalchemy import BigInteger, ColumnElement, Numeric, case, cast, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import (
    BillingWebhookEvent,
    ExecutionStep,
    IntegrationConnection,
    OrganizationSubscription,
    WorkflowExecution,
)
from app.models.enums import ConnectionStatus, ExecutionStatus, PlanKey

NEVER_RAN = ("DispatchFailed", "MissedSchedule", "WorkflowArchived")
ACTIVE_STATUSES = (
    ExecutionStatus.PENDING.value,
    ExecutionStatus.RUNNING.value,
    ExecutionStatus.WAITING_APPROVAL.value,
)


# A stored usage value is trusted only when it is a plain non-negative number of at most 15 digits.
_PLAIN_NUMBER = r"^[0-9]{1,15}(\.[0-9]+)?$"


def _token_count(key: str) -> ColumnElement[int]:
    """``details->>key`` as a whole number, 0 when absent or not a plain number. A cast would make
    one malformed row ("12.5", "abc", a nested object) fail every usage query of the organization,
    and with it every execution start."""
    value = ExecutionStep.details[key].astext
    return case(
        (value.op("~")(_PLAIN_NUMBER), func.trunc(cast(value, Numeric)).cast(BigInteger)),
        else_=0,
    )


class BillingRepository:
    """Every method takes the organization explicitly and filters by it."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def lock_subscription(self, organization_id: uuid.UUID) -> OrganizationSubscription:
        """The organization's subscription row, locked (FOR UPDATE) until the transaction ends.

        Creates the free-plan row first if needed; two concurrent first uses race on the unique
        constraint, and ON CONFLICT DO NOTHING lets the loser wait and then lock the winner's row.
        """
        self.session.execute(
            pg_insert(OrganizationSubscription)
            .values(organization_id=organization_id, plan_key=PlanKey.FREE.value)
            .on_conflict_do_nothing(index_elements=["organization_id"])
        )
        return self.session.scalars(
            select(OrganizationSubscription)
            .where(OrganizationSubscription.organization_id == organization_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one()

    def get_subscription(self, organization_id: uuid.UUID) -> OrganizationSubscription | None:
        return self.session.scalars(
            select(OrganizationSubscription).where(
                OrganizationSubscription.organization_id == organization_id
            )
        ).one_or_none()

    def daily_usage(
        self, organization_id: uuid.UUID, start: dt.datetime, end: dt.datetime
    ) -> list[tuple[dt.date, int, int]]:
        """(UTC day, executions, tokens) for each day in [start, end) that has any activity."""
        run_day = func.date_trunc("day", func.timezone("UTC", WorkflowExecution.created_at))
        runs = {
            day.date(): count
            for day, count in self.session.execute(
                select(run_day, func.count())
                .where(
                    WorkflowExecution.organization_id == organization_id,
                    WorkflowExecution.created_at >= start,
                    WorkflowExecution.created_at < end,
                )
                .group_by(run_day)
            )
        }
        step_day = func.date_trunc("day", func.timezone("UTC", ExecutionStep.created_at))
        step_tokens = _token_count("prompt_tokens") + _token_count("completion_tokens")
        tokens = {
            day.date(): int(total)
            for day, total in self.session.execute(
                select(step_day, func.sum(step_tokens))
                .where(
                    ExecutionStep.organization_id == organization_id,
                    ExecutionStep.created_at >= start,
                    ExecutionStep.created_at < end,
                )
                .group_by(step_day)
            )
        }
        days = sorted(runs.keys() | tokens.keys())
        return [(day, runs.get(day, 0), tokens.get(day, 0)) for day in days]

    def count_executions(
        self, organization_id: uuid.UUID, start: dt.datetime, end: dt.datetime
    ) -> int:
        """Runs created in [start, end): manual, run-now and scheduled alike.

        Rows that never ran do not count: dispatch failures (the engine never accepted them) and
        scheduled fires that were dropped (missed, or the workflow was archived; ADR-015).
        """
        error_type = WorkflowExecution.error["type"].astext
        query = select(func.count()).where(
            WorkflowExecution.organization_id == organization_id,
            WorkflowExecution.created_at >= start,
            WorkflowExecution.created_at < end,
            error_type.is_(None) | error_type.not_in(NEVER_RAN),
        )
        return int(self.session.scalar(query) or 0)

    def count_active_executions(self, organization_id: uuid.UUID) -> int:
        query = select(func.count()).where(
            WorkflowExecution.organization_id == organization_id,
            WorkflowExecution.status.in_(ACTIVE_STATUSES),
        )
        return int(self.session.scalar(query) or 0)

    def sum_tokens(self, organization_id: uuid.UUID, start: dt.datetime, end: dt.datetime) -> int:
        tokens = _token_count("prompt_tokens") + _token_count("completion_tokens")
        query = select(func.coalesce(func.sum(tokens), 0)).where(
            ExecutionStep.organization_id == organization_id,
            ExecutionStep.created_at >= start,
            ExecutionStep.created_at < end,
        )
        return int(self.session.scalar(query) or 0)

    def count_integrations(self, organization_id: uuid.UUID) -> int:
        query = select(func.count()).where(
            IntegrationConnection.organization_id == organization_id,
            IntegrationConnection.status != ConnectionStatus.REVOKED.value,
        )
        return int(self.session.scalar(query) or 0)

    def record_webhook_event(
        self,
        *,
        organization_id: uuid.UUID,
        provider: str,
        event_id: str,
        event_type: str,
        outcome: str = "processed",
    ) -> bool:
        """Record the event; False if this (provider, event id) was already processed."""
        result = self.session.execute(
            pg_insert(BillingWebhookEvent)
            .values(
                organization_id=organization_id,
                provider=provider,
                event_id=event_id,
                event_type=event_type,
                outcome=outcome,
            )
            .on_conflict_do_nothing(index_elements=["provider", "event_id"])
            .returning(BillingWebhookEvent.id)
        )
        return result.first() is not None
