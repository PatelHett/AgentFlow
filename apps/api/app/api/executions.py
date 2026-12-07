import datetime as dt
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.api.dependencies import (
    bearer_scheme,
    get_auth_service,
    get_clock,
    get_db_session,
    get_execution_dispatcher,
    get_org_scope,
    get_settings,
    get_stream_session_factory,
    get_stream_sleep,
    get_trace_id,
)
from app.api.rate_limits import rate_limited
from app.core.config import Settings
from app.models.enums import TriggerType
from app.repositories.scoped import ExecutionFilters, OrgScope
from app.schemas.executions import (
    EventPage,
    ExecutionCreate,
    ExecutionPage,
    ExecutionResponse,
    PayloadResponse,
    StepPage,
    StepResponse,
    StreamToken,
)
from app.services.auth import AuthService, Clock
from app.services.errors import AuthenticationError
from app.services.execution_stream import (
    SessionFactory,
    Sleep,
    check_claims,
    issue_stream_token,
    open_stream_scope,
    parse_last_event_id,
    stream_events,
)
from app.services.executions import ExecutionDispatcher, ExecutionService
from app.services.stream_leases import acquire_stream_slot, release_stream_slot
from app.services.stream_tokens import StreamTokenSigner

STREAM_SLOT_GRACE = 30  # seconds past stream_max_seconds before a lost slot frees itself

# Every route echoes the request's trace id in the X-Trace-Id response header.
router = APIRouter(
    prefix="/organizations/{organization_id}/executions",
    tags=["executions"],
    dependencies=[Depends(get_trace_id)],
)

SessionDep = Annotated[Session, Depends(get_db_session)]
ScopeDep = Annotated[OrgScope, Depends(get_org_scope)]
ClockDep = Annotated[Clock, Depends(get_clock)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
DispatcherDep = Annotated[ExecutionDispatcher, Depends(get_execution_dispatcher)]
TraceDep = Annotated[str, Depends(get_trace_id)]
LimitParam = Annotated[int, Query(ge=1, le=200, description="Page size")]
CursorParam = Annotated[str | None, Query(description="The next_cursor of the previous page")]


def _service(
    session: Session,
    scope: OrgScope,
    clock: Clock,
    dispatcher: ExecutionDispatcher,
    settings: Settings,
) -> ExecutionService:
    return ExecutionService(session, scope, clock, dispatcher, settings.execution_timeout_seconds)


@router.post(
    "",
    response_model=ExecutionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limited("execution_start"))],
)
def start_execution(
    body: ExecutionCreate,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
    trace_id: TraceDep,
) -> ExecutionResponse:
    return _service(session, scope, clock, dispatcher, settings).start(body, trace_id)


@router.post(
    "/{execution_id}/rerun",
    response_model=ExecutionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limited("execution_start"))],
)
def rerun_execution(
    execution_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
    trace_id: TraceDep,
) -> ExecutionResponse:
    """Run again: a new execution of the same Workflow Version with the same (stored) input."""
    service = _service(session, scope, clock, dispatcher, settings)
    return service.rerun(execution_id, trace_id)


@router.get("", response_model=ExecutionPage)
def list_executions(
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
    limit: LimitParam = 50,
    cursor: CursorParam = None,
    status: Annotated[str | None, Query()] = None,
    workflow_id: Annotated[uuid.UUID | None, Query()] = None,
    trigger_type: Annotated[TriggerType | None, Query()] = None,
    created_from: Annotated[
        dt.datetime | None, Query(description="Created at or after this instant")
    ] = None,
    created_to: Annotated[
        dt.datetime | None, Query(description="Created before this instant (exclusive)")
    ] = None,
    q: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=200,
            description="Case-insensitive text in the workflow name or the failure reason. "
            "Metadata only: inputs, outputs and step payloads are never searched.",
        ),
    ] = None,
) -> ExecutionPage:
    service = _service(session, scope, clock, dispatcher, settings)
    filters = ExecutionFilters(
        trigger_type=trigger_type.value if trigger_type else None,
        created_from=created_from,
        created_to=created_to,
        search=q.strip() or None if q else None,
    )
    return service.list_history(
        limit=limit, cursor=cursor, status=status, workflow_id=workflow_id, filters=filters
    )


@router.get("/{execution_id}", response_model=ExecutionResponse)
def get_execution(
    execution_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
) -> ExecutionResponse:
    return _service(session, scope, clock, dispatcher, settings).get(execution_id)


@router.get("/{execution_id}/steps", response_model=StepPage)
def list_steps(
    execution_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
    limit: LimitParam = 50,
    cursor: CursorParam = None,
    node_id: Annotated[str | None, Query()] = None,
) -> StepPage:
    service = _service(session, scope, clock, dispatcher, settings)
    return service.list_steps(execution_id, limit=limit, cursor=cursor, node_id=node_id)


@router.get("/{execution_id}/steps/{step_id}", response_model=StepResponse)
def get_step(
    execution_id: uuid.UUID,
    step_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
) -> StepResponse:
    """One Step with its redacted payloads (a payload over 64 KiB is previewed, see ``payload``)."""
    return _service(session, scope, clock, dispatcher, settings).get_step(execution_id, step_id)


@router.get("/{execution_id}/steps/{step_id}/payload", response_model=PayloadResponse)
def get_step_payload(
    execution_id: uuid.UUID,
    step_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
    part: Annotated[str, Query(pattern="^(input|output|error)$")],
) -> PayloadResponse:
    """The full redacted content of one payload of a Step."""
    service = _service(session, scope, clock, dispatcher, settings)
    return service.get_step_payload(execution_id, step_id, part)


@router.get("/{execution_id}/logs", response_model=EventPage)
def list_logs(
    execution_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
    limit: LimitParam = 100,
    cursor: CursorParam = None,
    level: Annotated[str | None, Query(pattern="^(debug|info|warning|error)$")] = None,
    node_id: Annotated[str | None, Query()] = None,
) -> EventPage:
    service = _service(session, scope, clock, dispatcher, settings)
    return service.list_logs(execution_id, limit=limit, cursor=cursor, level=level, node_id=node_id)


@router.post(
    "/{execution_id}/cancel",
    response_model=ExecutionResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def cancel_execution(
    execution_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    dispatcher: DispatcherDep,
    settings: SettingsDep,
) -> ExecutionResponse:
    return _service(session, scope, clock, dispatcher, settings).cancel(execution_id)


def _signer(settings: Settings) -> StreamTokenSigner:
    if settings.auth_signing_key is None:
        raise RuntimeError("AGENTFLOW_AUTH_SIGNING_KEY is not configured")
    return StreamTokenSigner(settings.auth_signing_key.get_secret_value())


@router.post("/{execution_id}/stream-token", response_model=StreamToken)
def create_stream_token(
    execution_id: uuid.UUID,
    scope: ScopeDep,
    session: SessionDep,
    clock: ClockDep,
    settings: SettingsDep,
) -> StreamToken:
    """Trade the bearer access token for a token that opens this one execution's event stream.

    Needed because a browser's EventSource cannot send an Authorization header.
    """
    return issue_stream_token(
        session,
        scope,
        _signer(settings),
        execution_id,
        clock(),
        dt.timedelta(seconds=settings.stream_token_ttl_seconds),
    )


@router.get("/{execution_id}/stream", response_class=StreamingResponse)
def stream_execution(
    organization_id: uuid.UUID,
    execution_id: uuid.UUID,
    session: SessionDep,
    clock: ClockDep,
    settings: SettingsDep,
    auth: Annotated[AuthService, Depends(get_auth_service)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    open_session: Annotated[SessionFactory, Depends(get_stream_session_factory)],
    sleep: Annotated[Sleep, Depends(get_stream_sleep)],
    trace_id: TraceDep,
    stream_token: Annotated[str | None, Query(description="From POST .../stream-token")] = None,
    last_event_id: Annotated[str | None, Query(description="Resume after this seq")] = None,
    last_event_id_header: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
) -> StreamingResponse:
    """Server-Sent Events: every status change and log record of the execution, as it happens.

    Authenticate with ``?stream_token=`` (browsers) or a bearer access token (other clients).
    """
    jti: str | None = None
    if stream_token is not None:
        claims = _signer(settings).verify(stream_token, now=clock())
        check_claims(claims, organization_id, execution_id)
        user_id = claims.user_id
        jti = claims.jti
    elif credentials is not None:
        user_id = auth.authenticate(credentials.credentials).user_id
    else:
        raise AuthenticationError("missing stream token")
    scope = open_stream_scope(session, user_id, organization_id, execution_id)
    now = clock()
    slot = acquire_stream_slot(
        session,
        organization_id=organization_id,
        user_id=user_id,
        execution_id=execution_id,
        now=now,
        expires_at=now + dt.timedelta(seconds=settings.stream_max_seconds + STREAM_SLOT_GRACE),
        jti=jti,
        max_per_user=settings.stream_max_per_user,
        max_per_org=settings.stream_max_per_org,
    )

    def release() -> None:
        with open_session() as closing:
            release_stream_slot(closing, slot, clock())

    events = stream_events(
        open_session,
        scope,
        execution_id,
        after_seq=parse_last_event_id(last_event_id_header or last_event_id),
        sleep=sleep,
        interval=settings.stream_poll_interval_seconds,
        max_seconds=settings.stream_max_seconds,
        on_close=release,
    )
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "X-Trace-Id": trace_id},
    )
