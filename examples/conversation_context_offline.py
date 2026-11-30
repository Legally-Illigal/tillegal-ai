"""Two linear turns through the production preparation entrypoint and fixture QA/Verify graph."""

import asyncio
import json

from examples.orchestrator_verify_offline import fixture_verified_workflow
from src.applications.tillegal.conversation import ContextResolver, ConversationService
from src.applications.tillegal.graphs.display import render_workflow_display
from src.framework.runtime.execution_context import ExecutionContext


async def main():
    workflow, question, *_ = fixture_verified_workflow()

    async def complete(**kwargs):
        value = json.loads(kwargs["user"])
        assert value["prompt"] == "Vậy trường hợp đó thì sao?"
        return json.dumps(
            dict(
                status="READY",
                resolved_question=question,
                clarification=None,
                history_used=True,
                used_history_turns=[0],
                reason_code="CONTEXT_RESOLVED",
            )
        )

    service = ConversationService(workflow, resolver=ContextResolver(complete, "fixture/context"))
    first = await service.execute(question, ExecutionContext(run_id="turn-1", request_id="req-1"))
    turns = [
        {"role": "user", "content": question},
        {"role": "assistant", "content": render_workflow_display(first.workflow_output)},
    ]
    second = await service.execute(
        "Vậy trường hợp đó thì sao?", ExecutionContext(run_id="turn-2", request_id="req-2"), history=turns
    )
    for output in (first, second):
        print(
            json.dumps(
                dict(
                    resolution=output.resolution.model_dump(),
                    trace=output.trace,
                    workflow_status=output.workflow_status,
                    verification_status=output.workflow_output.verification_status,
                    content=render_workflow_display(output.workflow_output),
                ),
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
