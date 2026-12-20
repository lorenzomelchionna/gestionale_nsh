"""
One door for everyone.

Staff and clients live in different tables and carry different tokens, but they
sign in from the same screen, so the resolution has to happen here rather than
by asking the person which kind of account they have.

The token this returns decides what the bearer can reach: a client token is
marked `type: client` and is rejected on staff routes by `get_current_user`.
That marking is the whole boundary — an unmarked client token would be
indistinguishable from a staff one, which is exactly the escalation this
codebase already had once.
"""
from typing import Annotated, Literal, Optional

from fastapi import Request, APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.rate_limit import limiter
from app.models.user import User
from app.schemas.common import TokenResponse
from app.schemas.user import UserLogin
from app.services.accesso import riconosci
from app.utils.auth import create_access_token, create_refresh_token

router = APIRouter(prefix="/auth", tags=["Auth"])

CLIENT_TOKEN_TYPE = "client"


class SignInResponse(TokenResponse):
    """A token plus what it is, so the caller knows where to send the person."""
    audience: Literal["staff", "client"]
    role: Optional[str] = None


@router.post("/login", response_model=SignInResponse)
@limiter.limit("10/minute")
async def login(
    request: Request, payload: UserLogin, db: Annotated[AsyncSession, Depends(get_db)]
):
    """
    Sign in as staff or as a client, whichever the address belongs to.

    Staff is tried first. Registration refuses an address already used by staff
    (and vice versa) so the two can no longer overlap, but rows written before
    that guard existed still could, and the salon's own account has to win.
    """
    persona = await riconosci(db, payload.email, payload.password)
    if isinstance(persona, JSONResponse):
        return persona
    if isinstance(persona, User):
        return SignInResponse(
            access_token=create_access_token(persona.id, {"role": persona.role}),
            refresh_token=create_refresh_token(persona.id, {"role": persona.role}),
            audience="staff",
            role=persona.role.value if hasattr(persona.role, "value") else str(persona.role),
        )
    return SignInResponse(
        # `type` is what keeps this token off the staff routes.
        access_token=create_access_token(persona.id, {"type": CLIENT_TOKEN_TYPE}),
        refresh_token=create_refresh_token(persona.id, {"type": CLIENT_TOKEN_TYPE}),
        audience="client",
    )
