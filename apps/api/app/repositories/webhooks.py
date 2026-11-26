"""Webhook persistence (ADR-028).

``WebhookRepository`` is organization scoped like every other repository. The one exception is
``find_by_public_id``: a delivery arrives with no user and no organization, only the unguessable
URL id, so that lookup is the way an organization is *discovered*. Everything after it uses the
webhook's own ``organization_id``.
"""

import datetime as dt
import uuid
from collections.abc import Sequence

from sqlalchemy import Select, delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import Webhook, WebhookDelivery
from app.repositories.scoped import ScopedRepository


class WebhookRepository(ScopedRepository[Webhook]):
    """Live (not deleted) webhooks of one organization."""

    model = Webhook

    def _scoped(self) -> Select[tuple[Webhook]]:
        return super()._scoped().where(Webhook.deleted_at.is_(None))

    def list_live(self) -> Sequence[Webhook]:
        return self.session.scalars(self._scoped().order_by(Webhook.created_at, Webhook.id)).all()

    def count_live(self) -> int:
        """Live webhooks including disabled ones; deleted ones do not count."""
        return int(
            self.session.scalar(
                select(func.count())
                .select_from(Webhook)
                .where(
                    Webhook.organization_id == self.scope.organization_id,
                    Webhook.deleted_at.is_(None),
                )
            )
            or 0
        )

    def find_by_name(self, name: str) -> Webhook | None:
        return self.session.scalars(self._scoped().where(Webhook.name == name)).one_or_none()

    def get_for_update(self, webhook_id: uuid.UUID) -> Webhook | None:
        return self.session.scalars(
            self._scoped()
            .where(Webhook.id == webhook_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).one_or_none()


def find_by_public_id(session: Session, public_id: str) -> Webhook | None:
    """The live webhook behind a public URL id (any organization), or None."""
    return session.scalars(
        select(Webhook).where(Webhook.public_id == public_id, Webhook.deleted_at.is_(None))
    ).one_or_none()


class DeliveryRepository:
    """Replay claims and idempotency records of one webhook."""

    def __init__(self, session: Session, webhook: Webhook) -> None:
        self._db = session
        self._webhook = webhook

    def purge_expired(self, now: dt.datetime) -> None:
        self._db.execute(
            delete(WebhookDelivery).where(
                WebhookDelivery.webhook_id == self._webhook.id, WebhookDelivery.expires_at <= now
            )
        )

    def claim(
        self,
        *,
        replay_key: str,
        idempotency_key_hash: str | None,
        request_hash: str,
        received_at: dt.datetime,
        expires_at: dt.datetime,
    ) -> uuid.UUID | None:
        """Insert the claim; None if the replay key or the idempotency key is already taken.

        ``ON CONFLICT DO NOTHING`` (no target) covers both unique constraints. Concurrent inserts
        of the same key wait for the first transaction: if it commits, the loser inserts nothing;
        if it rolls back (quota refusal), the loser proceeds.
        """
        row = self._db.execute(
            pg_insert(WebhookDelivery)
            .values(
                organization_id=self._webhook.organization_id,
                webhook_id=self._webhook.id,
                replay_key=replay_key,
                idempotency_key_hash=idempotency_key_hash,
                request_hash=request_hash,
                received_at=received_at,
                expires_at=expires_at,
            )
            .on_conflict_do_nothing()
            .returning(WebhookDelivery.id)
        ).first()
        return None if row is None else row[0]

    def replay_seen(self, replay_key: str, now: dt.datetime) -> bool:
        """A cheap read-only pre-check; the unique insert in ``claim`` is what decides races."""
        return (
            self._db.scalar(
                select(WebhookDelivery.id).where(
                    WebhookDelivery.webhook_id == self._webhook.id,
                    WebhookDelivery.replay_key == replay_key,
                    WebhookDelivery.expires_at > now,
                )
            )
            is not None
        )

    def get(self, delivery_id: uuid.UUID) -> WebhookDelivery:
        return self._db.scalars(
            select(WebhookDelivery).where(WebhookDelivery.id == delivery_id)
        ).one()

    def by_idempotency_key(self, key_hash: str) -> WebhookDelivery | None:
        return self._db.scalars(
            select(WebhookDelivery).where(
                WebhookDelivery.webhook_id == self._webhook.id,
                WebhookDelivery.idempotency_key_hash == key_hash,
            )
        ).one_or_none()
