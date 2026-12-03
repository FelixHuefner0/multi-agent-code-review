"""Programmatic entry point: `await review(request)` → CodeReview.

Used by the CLI, the benchmark (Person 3) and the integration tests (Person 4).
"""

from google.adk import Runner
from google.adk.sessions import BaseSessionService, InMemorySessionService
from google.genai import types

from . import memory
from .agent import root_agent
from .schemas import CodeReview, ReviewRequest

APP_NAME = "code_review"


async def review(
    request: ReviewRequest,
    user_id: str = "local_user",
    session_service: BaseSessionService | None = None,
) -> CodeReview:
    """Runs the whole multi-agent review for one request in a fresh session."""
    session_service = session_service or InMemorySessionService()
    runner = Runner(agent=root_agent, app_name=APP_NAME, session_service=session_service)
    session = await session_service.create_session(app_name=APP_NAME, user_id=user_id)
    message = types.Content(role="user", parts=[types.Part(text=request.model_dump_json())])

    async for _ in runner.run_async(user_id=user_id, session_id=session.id, new_message=message):
        pass

    session = await session_service.get_session(app_name=APP_NAME, user_id=user_id, session_id=session.id)
    return CodeReview.model_validate(session.state[memory.FINAL_REVIEW])
