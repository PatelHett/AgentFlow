import datetime as dt
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models import AuthSession, User
from app.repositories.auth import SessionRepository
from app.repositories.identity import IdentityRepository
from app.repositories.scoped import AuditLogRepository, OrgScope
from app.schemas.auth import MembershipResponse, MeResponse, TokenResponse
from app.services.errors import AuthenticationError
from app.services.oidc import OidcProvider
from app.services.tokens import AccessTokenSigner, hash_token, new_opaque_token

logger = logging.getLogger(__name__)
Clock = Callable[[], dt.datetime]


@dataclass(frozen=True)
class Principal:
    """The authenticated caller. Established only from a valid, live server-side session."""

    user_id: uuid.UUID
    session_id: uuid.UUID


class AuthService:
    def __init__(
        self,
        session: Session,
        settings: Settings,
        provider: Callable[[], OidcProvider],
        clock: Clock,
    ) -> None:
        if settings.auth_signing_key is None:
            raise RuntimeError("AGENTFLOW_AUTH_SIGNING_KEY is not configured")
        self._db = session
        self._settings = settings
        self._provider = provider  # built lazily: only login needs an identity provider
        self._clock = clock
        self._signer = AccessTokenSigner(settings.auth_signing_key.get_secret_value())
        self._sessions = SessionRepository(session)
        self._identity = IdentityRepository(session)

    def login(self, credential: str) -> TokenResponse:
        identity = self._provider().verify(credential)
        user = self._identity.get_user_by_email(identity.email) or self._identity.create_user(
            email=identity.email, display_name=identity.display_name
        )
        now = self._clock()
        refresh_token = new_opaque_token()
        row = self._sessions.create(
            user_id=user.id,
            refresh_token_hash=hash_token(refresh_token),
            expires_at=now + dt.timedelta(seconds=self._settings.session_ttl_seconds),
        )
        response = self._tokens(row, refresh_token, now)
        self._db.commit()
        return response

    def refresh(self, refresh_token: str) -> TokenResponse:
        now = self._clock()
        token_hash = hash_token(refresh_token)
        row = self._sessions.get_by_refresh_hash(token_hash)
        if row is None:
            # A token that was valid once but has been rotated: it was copied. Kill the session.
            reused = self._sessions.get_by_rotated_hash(token_hash)
            if reused is not None and self._is_live(reused, now):
                self._revoke_for_reuse(reused, now)
                self._db.commit()
            else:
                self._db.rollback()
            raise AuthenticationError("invalid refresh token")
        if not self._is_live(row, now):
            self._db.rollback()
            raise AuthenticationError("invalid refresh token")
        new_refresh_token = new_opaque_token()
        self._sessions.rotate(row, hash_token(new_refresh_token))
        response = self._tokens(row, new_refresh_token, now)
        self._db.commit()
        return response

    def _revoke_for_reuse(self, row: AuthSession, now: dt.datetime) -> None:
        """Revoke the whole token family and leave an audit entry in each of the user's orgs."""
        self._sessions.revoke(row, now)
        for org, role in self._identity.list_memberships(row.user_id):
            scope = OrgScope(org.id, row.user_id, role)
            AuditLogRepository(self._db, scope).record(
                "auth.refresh_token_reused", "auth_session", resource_id=row.id
            )
        logger.warning("refresh token reuse detected: session %s revoked", row.id)

    def logout(self, principal: Principal) -> None:
        row = self._sessions.get(principal.session_id)
        if row is not None:
            self._sessions.revoke(row, self._clock())
            self._db.commit()

    def authenticate(self, access_token: str) -> Principal:
        """Verify the token AND that its server-side session is still live (revocation)."""
        now = self._clock()
        claims = self._signer.verify(access_token, now=now)
        row = self._sessions.get(claims.session_id)
        if row is None or row.user_id != claims.user_id or not self._is_live(row, now):
            raise AuthenticationError("session is not active")
        return Principal(user_id=row.user_id, session_id=row.id)

    def me(self, principal: Principal) -> MeResponse:
        user = self._identity.get_user(principal.user_id)
        if user is None:  # pragma: no cover - sessions reference users by foreign key
            raise AuthenticationError("unknown user")
        return self._me(user)

    def _me(self, user: User) -> MeResponse:
        memberships = [
            MembershipResponse(organization_id=org.id, organization_name=org.name, role=role.value)
            for org, role in self._identity.list_memberships(user.id)
        ]
        return MeResponse(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            memberships=memberships,
        )

    @staticmethod
    def _is_live(row: AuthSession, now: dt.datetime) -> bool:
        return row.revoked_at is None and row.expires_at > now

    def _tokens(self, row: AuthSession, refresh_token: str, now: dt.datetime) -> TokenResponse:
        ttl = dt.timedelta(seconds=self._settings.access_token_ttl_seconds)
        expires_at = min(now + ttl, row.expires_at)
        access_token = self._signer.issue(
            user_id=row.user_id, session_id=row.id, issued_at=now, expires_at=expires_at
        )
        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=int((expires_at - now).total_seconds()),
        )
