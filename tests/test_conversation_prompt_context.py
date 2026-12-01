import json

import pytest

from dang.core.responder import LLMFinalResponseGenerator
from dang.planner.planner import Planner
from dang.providers.contracts import GenerationResponse
from dang.providers.routing import ModelRoutingPolicy


class RouterFake:
    def __init__(self, content):
        self.content = content
        self.requests = []

    async def generate(self, *, request, policy):
        self.requests.append(request)
        return GenerationResponse(
            content=self.content,
            provider_id="test",
            model_id="test-model",
        )


@pytest.mark.asyncio
async def test_planner_receives_conversation_history_separately_from_rag():
    response = {
        "goal": "Answer using previous decision",
        "final_response_instructions": "Use verified context only",
        "steps": [{
            "step_id": "step_1",
            "kind": "respond",
            "purpose": "Respond to the user",
            "tool_id": None,
            "arguments": {},
            "depends_on": [],
        }],
    }
    router = RouterFake(json.dumps(response))
    planner = Planner(
        model_router=router,
        routing_policy=ModelRoutingPolicy(),
    )
    await planner.plan(
        user_request="Continue",
        tools=[],
        role="viewer",
        language="en",
        knowledge_context="Company policy documents",
        conversation_context="Earlier, the user chose option B.",
    )
    prompt = json.loads(router.requests[0].messages[1].content)
    assert prompt["retrieved_knowledge"] == "Company policy documents"
    assert prompt["conversation_context"] == "Earlier, the user chose option B."


@pytest.mark.asyncio
async def test_final_responder_keeps_conversation_history_distinct_from_knowledge():
    router = RouterFake("The answer is option B.")
    responder = LLMFinalResponseGenerator(
        model_router=router,
        routing_policy=ModelRoutingPolicy(),
    )
    await responder.generate(
        user_request="Continue",
        language="en",
        data_classification="internal",
        knowledge_context="Company policy",
        conversation_context="Earlier, the user chose option B.",
        plan_goal="Continue the previous task",
        response_instructions="Be concise",
        execution_results=[],
    )
    prompt = json.loads(router.requests[0].messages[1].content)
    assert prompt["verified_knowledge_context"] == "Company policy"
    assert prompt["historical_conversation_context"] == (
        "Earlier, the user chose option B."
    )
