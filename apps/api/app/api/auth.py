from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.dependencies import get_auth_service, get_principal
from app.api.rate_limits import login_account_limit, rate_limited
from app.schemas.auth import LoginRequest, MeResponse, RefreshRequest, TokenResponse
from app.services.auth import AuthService, Principal

router = APIRouter(prefix="/auth", tags=["auth"])

AuthDep = Annotated[AuthService, Depends(get_auth_service)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]


# login and refresh are the only routes that do not require an access token: they are how one is
# obtained, and they authenticate with a provider credential / refresh token instead.
@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(rate_limited("login")), Depends(login_account_limit)],
)
def login(body: LoginRequest, auth: AuthDep) -> TokenResponse:
    return auth.login(body.credential)


@router.post(
    "/refresh", response_model=TokenResponse, dependencies=[Depends(rate_limited("refresh"))]
)
def refresh(body: RefreshRequest, auth: AuthDep) -> TokenResponse:
    return auth.refresh(body.refresh_token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(principal: PrincipalDep, auth: AuthDep) -> Response:
    auth.logout(principal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=MeResponse)
def me(principal: PrincipalDep, auth: AuthDep) -> MeResponse:
    return auth.me(principal)
