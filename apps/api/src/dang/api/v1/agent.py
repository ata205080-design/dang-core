from __future__ import annotations

import logging
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from dang.api.v1.contracts import AgentRunBody
from dang.audit.events import AuditEvent
from dang.core.dependencies import get_runtime
from dang.conversations.store import ConversationAccessError, ConversationIdempotencyConflict
from dang.core.durable_recovery import DurableHarnessAdmissionError, DurableRecoveryOutcome
from dang.guardrails.prompt_security import PromptSecurityBlocked, PromptSecurityUnavailable
from dang.integrations.supabase_identity import (
    AuthenticatedOrganizationUser,
    IdentityAuthenticationError,
    IdentityAuthorizationError,
    IdentityProviderUnavailableError,
)
from dang.tools.contracts import TrustedExecutionContext

logger = logging.getLogger(__name__)
router = APIRouter()
agent_bearer = HTTPBearer(auto_error=False)


@router.post("/v1/agent/run", tags=["agent"])
async def run_agent(
    request: Request,
    body: AgentRunBody,
    credentials: HTTPAuthorizationCredentials | None = Depends(agent_bearer),  # noqa: B008
) -> dict:
    runtime = get_runtime(request)
    agent_core = runtime.agent_core
    identity_provider = runtime.identity_provider
    conversation_store = runtime.conversation_store
    conversation_memory_service = runtime.conversation_memory_service
    if agent_core is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agent Core is not configured",
        )
    if body.conversation_id is not None and conversation_store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Conversation memory is not configured",
        )
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer access token is required",
        )
    try:
        identity: AuthenticatedOrganizationUser = await identity_provider.authenticate(
            access_token=credentials.credentials,
            organization_id=body.organization_id,
        )
    except IdentityAuthenticationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired access token",
        ) from exc
    except IdentityAuthorizationError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Active organization membership is required",
        ) from exc
    except IdentityProviderUnavailableError as exc:
        logger.exception("Supabase identity verification failed")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Identity verification service is unavailable",
        ) from exc

    request_id = body.request_id or uuid4()
    conversation_id = body.conversation_id
    conversation_context = ""
    access_token = credentials.credentials

    if conversation_store is not None:
        try:
            if conversation_id is None:
                conversation_id = await conversation_store.create_conversation(
                    organization_id=identity.organization_id,
                    request_id=request_id,
                    title=body.message[:160],
                    access_token=access_token,
                )
            else:
                await conversation_store.load_context(
                    conversation_id=conversation_id,
                    organization_id=identity.organization_id,
                    access_token=access_token,
                )

            await conversation_store.append_message(
                conversation_id=conversation_id,
                organization_id=identity.organization_id,
                request_id=request_id,
                role="user",
                content=body.message,
                access_token=access_token,
            )
            if conversation_memory_service is not None:
                loaded_context = await conversation_memory_service.load(
                    conversation_id=conversation_id,
                    organization_id=identity.organization_id,
                    access_token=access_token,
                )
            else:
                loaded_context = await conversation_store.load_context(
                    conversation_id=conversation_id,
                    organization_id=identity.organization_id,
                    access_token=access_token,
                )
            conversation_context = loaded_context.render()
        except ConversationIdempotencyConflict as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Request ID was reused with different conversation data",
            ) from exc
        except ConversationAccessError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Conversation is unavailable",
            ) from exc
        except httpx.HTTPError as exc:
            logger.exception("Conversation persistence failed")
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Conversation service is unavailable",
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Conversation request is invalid",
            ) from exc

    context = TrustedExecutionContext(
        request_id=request_id,
        trace_id=uuid4(),
        organization_id=identity.organization_id,
        user_id=identity.user_id,
        role=identity.role,
        permissions=set(),
    )
    try:
        result = await agent_core.handle(
            user_request=body.message,
            context=context,
            language=body.language,
            data_classification="internal",
            conversation_context=conversation_context,
            access_token=access_token,
        )
    except PromptSecurityBlocked as exc:
        try:
            await runtime.audit_writer.record(
                AuditEvent(
                    organization_id=identity.organization_id,
                    actor_user_id=identity.user_id,
                    event_type="prompt_security.blocked",
                    outcome="denied",
                    target_type="agent_run",
                    target_id=str(request_id),
                    trace_id=str(context.trace_id),
                    details={"request_id": str(request_id), "reason_code": "prompt_security_block"},
                ),
                required=True,
            )
        except Exception as audit_exc:
            logger.exception("Mandatory prompt-security audit write failed")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Security audit is temporarily unavailable",
            ) from audit_exc
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The request was blocked by the security policy",
        ) from exc
    except PromptSecurityUnavailable as exc:
        logger.exception("Required prompt security classifier is unavailable")
        try:
            await runtime.audit_writer.record(
                AuditEvent(
                    organization_id=identity.organization_id,
                    actor_user_id=identity.user_id,
                    event_type="prompt_security.unavailable",
                    outcome="failure",
                    target_type="agent_run",
                    target_id=str(request_id),
                    trace_id=str(context.trace_id),
                    details={"request_id": str(request_id), "reason_code": "classifier_unavailable"},
                ),
                required=True,
            )
        except Exception as audit_exc:
            logger.exception("Mandatory prompt-security audit write failed")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Security audit is temporarily unavailable",
            ) from audit_exc
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Security verification is temporarily unavailable",
        ) from exc
    except DurableHarnessAdmissionError as exc:
        if exc.outcome == DurableRecoveryOutcome.WAITING:
            response_status = status.HTTP_202_ACCEPTED
        elif exc.outcome == DurableRecoveryOutcome.MANUAL_REVIEW:
            response_status = status.HTTP_423_LOCKED
        else:
            response_status = status.HTTP_409_CONFLICT
        raise HTTPException(
            status_code=response_status,
            detail={
                "code": f"DURABLE_HARNESS_{exc.outcome.value.upper()}",
                "message": exc.reason,
            },
        ) from exc
    except httpx.HTTPError as exc:
        logger.exception("Agent Core dependency failed")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Agent dependency is unavailable",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Agent request could not be processed",
        ) from exc
    except Exception as exc:
        logger.exception("Agent Core request failed")
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Agent request failed",
        ) from exc

    audit_event_type = None
    audit_outcome = None
    if result.status == "completed":
        audit_event_type, audit_outcome = "agent.run.completed", "success"
    elif result.status == "rejected":
        audit_event_type, audit_outcome = "agent.run.blocked", "denied"
    elif result.status == "failed":
        audit_event_type, audit_outcome = "agent.run.failed", "failure"
    if audit_event_type is not None:
        audit_details = {
            "request_id": str(request_id),
            "status": result.status,
        }
        if result.error_code:
            audit_details["error_code"] = result.error_code[:160]
        await runtime.audit_writer.record(
            AuditEvent(
                organization_id=identity.organization_id,
                actor_user_id=identity.user_id,
                event_type=audit_event_type,
                outcome=audit_outcome,
                target_type="agent_run",
                target_id=str(request_id),
                trace_id=str(context.trace_id),
                details=audit_details,
            )
        )

    if conversation_store is not None and conversation_id is not None and result.response:
        try:
            await conversation_store.append_message(
                conversation_id=conversation_id,
                organization_id=identity.organization_id,
                request_id=request_id,
                role="assistant",
                content=result.response,
                access_token=access_token,
            )
            if conversation_memory_service is not None:
                updated_context = await conversation_memory_service.load(
                    conversation_id=conversation_id,
                    organization_id=identity.organization_id,
                    access_token=access_token,
                )
                try:
                    await conversation_memory_service.refresh_summary(
                        context=updated_context,
                        language=body.language,
                        data_classification="internal",
                        access_token=access_token,
                    )
                except Exception:
                    logger.warning("Conversation summary refresh failed", exc_info=True)
        except httpx.HTTPError:
            logger.exception("Assistant response could not be persisted")

    run_status = str(result.status)
    audit_event_type = (
        "agent.run.completed"
        if run_status == "completed"
        else "agent.run.awaiting_approval"
        if run_status == "awaiting_approval"
        else "agent.run.blocked"
        if run_status == "rejected"
        else "agent.run.failed"
    )
    audit_outcome = (
        "success"
        if run_status == "completed"
        else "success"
        if run_status == "awaiting_approval"
        else "denied"
        if run_status == "rejected"
        else "failure"
    )
    audit_details: dict[str, object] = {
        "request_id": str(request_id),
        "status": run_status,
    }
    run_snapshot = getattr(result, "harness_snapshot", None)
    if run_snapshot is not None:
        audit_details["run_id"] = str(run_snapshot.run_id)
    await runtime.audit_writer.record(
        AuditEvent(
            organization_id=identity.organization_id,
            actor_user_id=identity.user_id,
            event_type=audit_event_type,
            outcome=audit_outcome,
            target_type="agent_run",
            target_id=str(run_snapshot.run_id) if run_snapshot is not None else str(request_id),
            trace_id=str(context.trace_id),
            details=audit_details,
        )
    )

    harness_snapshot = getattr(result, "harness_snapshot", None)
    harness_payload = None
    if harness_snapshot is not None:
        harness_payload = {
            "run_id": str(harness_snapshot.run_id),
            "state": harness_snapshot.state.value,
            "version": harness_snapshot.version,
            "checkpoint_version": harness_snapshot.checkpoint_version,
            "current_step_id": harness_snapshot.current_step_id,
            "counters": harness_snapshot.counters.model_dump(),
        }

    return {
        "status": result.status,
        "harness": harness_payload,
        "plan_id": str(result.plan.plan_id),
        "conversation_id": str(conversation_id) if conversation_id else None,
        "request_id": str(request_id),
        "response": result.response,
        "error_code": result.error_code,
        "operations": [
            {
                "step_id": step_id,
                "operation_id": (
                    str(tool_result.operation_id)
                    if tool_result.operation_id is not None
                    else None
                ),
                "status": tool_result.status.value,
            }
            for step_id, tool_result in result.step_results
        ],
        "approval_required": result.guardrails.status == "approval_required",
        "knowledge_sources": [
            {
                "document_id": str(source.document_id),
                "chunk_id": str(source.chunk_id),
                "score": source.score,
            }
            for source in getattr(result, "knowledge_sources", ())
        ],
    }
