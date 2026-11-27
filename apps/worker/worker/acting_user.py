"""Who an execution acts as (ADR-033).

A connection (a person's Gmail) may be used only by its owner, so every execution needs exactly
one *acting user*, read from trusted rows and never from request or workflow data:

* a manual run (or Playground run): the person who started it (``created_by_id``)
* a scheduled run: the schedule's creator (``workflow_schedules.created_by_id``)
* a webhook run: the webhook's creator (``webhooks.created_by_id``)

If none of those is known (a schedule created before creators were recorded, a deleted user), the
acting user is ``None`` and no personal connection resolves: the run fails closed.
"""

import uuid

from sqlalchemy import Connection, text

ACTING_USER_SQL = text(
    """
    SELECT COALESCE(e.created_by_id, s.created_by_id, w.created_by_id)
    FROM workflow_executions e
    LEFT JOIN workflow_schedules s
      ON s.id = e.schedule_id AND s.organization_id = e.organization_id
    LEFT JOIN webhooks w
      ON w.id = e.webhook_id AND w.organization_id = e.organization_id
    WHERE e.id = :execution AND e.organization_id = :organization
    """
)

# The owner must still belong to the organization: a person who left cannot keep a mailbox
# working for the schedules and webhooks they created.
IS_MEMBER_SQL = text(
    "SELECT 1 FROM organization_members WHERE organization_id = :organization AND user_id = :user"
)


def acting_user(
    conn: Connection, organization_id: uuid.UUID, execution_id: uuid.UUID
) -> uuid.UUID | None:
    value = conn.execute(
        ACTING_USER_SQL, {"execution": execution_id, "organization": organization_id}
    ).scalar_one_or_none()
    return None if value is None else uuid.UUID(str(value))


def is_member(conn: Connection, organization_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    found = conn.execute(
        IS_MEMBER_SQL, {"organization": organization_id, "user": user_id}
    ).scalar_one_or_none()
    return found is not None
