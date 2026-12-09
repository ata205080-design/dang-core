"""Opt-in customer text route; separate from the staff Agent API."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, StringConstraints

from dang.core.dependencies import get_runtime
from dang.customer_responder.knowledge import Slug
from dang.customer_responder.service import CustomerAnswer
from dang.integrations.supabase_identity import (
    IdentityAuthenticationError,
    IdentityProviderUnavailableError,
)

router = APIRouter()
customer_bearer = HTTPBearer(auto_error=False)


class CustomerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1200)]
    order_ref: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)] | None = None


@router.post("/v1/customer/{business_slug}/chat", tags=["customer"])
async def customer_chat(
    request: Request,
    response: Response,
    business_slug: Slug,
    body: CustomerRequest,
    authorization: Annotated[str | None, Header()] = None,
    credentials: HTTPAuthorizationCredentials | None = Depends(customer_bearer),  # noqa: B008
) -> CustomerAnswer:
    runtime = get_runtime(request)
    responder = runtime.customer_responder
    if responder is None:
        raise HTTPException(status_code=404, detail="Customer channel not available")
    business = responder.business(business_slug)
    if business is None:
        raise HTTPException(status_code=404, detail="Customer channel not available")

    customer_id = None
    if authorization is not None:
        if credentials is None or not credentials.credentials:
            raise HTTPException(status_code=401, detail="Invalid customer token")
        try:
            customer_id = await runtime.identity_provider.authenticate_user(
                access_token=credentials.credentials
            )
        except IdentityAuthenticationError:
            raise HTTPException(status_code=401, detail="Invalid customer token") from None
        except IdentityProviderUnavailableError:
            raise HTTPException(status_code=503, detail="Customer verification unavailable") from None

    response.headers["Cache-Control"] = "no-store"
    return responder.answer(
        business=business, message=body.message, order_ref=body.order_ref,
        verified_customer_id=customer_id,
    )
