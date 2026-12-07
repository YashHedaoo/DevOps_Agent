"""HTTP API for the DevOps helper agent."""

import logging
import os
import secrets
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

from app import __version__
from app.agent import DevOpsAgent
from app.config import get_settings

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("devops-agent")

app = FastAPI(title="DevOps Helper Agent", version=__version__)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class AskResponse(BaseModel):
    answer: str


@lru_cache
def get_agent() -> DevOpsAgent:
    return DevOpsAgent(get_settings())


def require_token(authorization: Annotated[str | None, Header()] = None) -> None:
    expected = get_settings().api_token
    if expected is None:
        return  # auth disabled
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not secrets.compare_digest(supplied.encode(), expected.encode()):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing token")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """Liveness: the process is up."""
    return {"status": "ok"}


@app.get("/readyz")
def readyz() -> dict[str, str]:
    """Readiness: the API key is configured."""
    if not (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="GEMINI_API_KEY not set")
    return {"status": "ready", "version": __version__}


@app.post("/ask", response_model=AskResponse, dependencies=[Depends(require_token)])
def ask(request: AskRequest, agent: Annotated[DevOpsAgent, Depends(get_agent)]) -> AskResponse:
    try:
        answer = agent.ask(request.question)
    except Exception:
        # Log the details, but never return internal errors to the caller.
        logger.exception("Agent request failed")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="The agent failed to answer") from None
    return AskResponse(answer=answer)
