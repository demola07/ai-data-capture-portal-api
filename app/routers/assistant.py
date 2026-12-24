"""Ask the data: a chat box in the portal that answers questions from the database."""
from typing import Literal

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models, oauth2
from ..database import get_db
from ..permissions import Permission
from ..services import assistant
from ..utils.rate_limit import RateLimiter

log = logging.getLogger(__name__)
router = APIRouter(prefix="/assistant", tags=["Assistant"])
ask_limiter = RateLimiter(limit=60, window_seconds=60 * 60)  # questions per person


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class AskIn(BaseModel):
    messages: list[Turn] = Field(min_length=1, max_length=30)


class AskOut(BaseModel):
    reply: str
    tools: list[str] = []


@router.post("/ask", response_model=AskOut)
def ask(body: AskIn, db: Session = Depends(get_db), actor: models.Staff = Depends(oauth2.require(Permission.ASSISTANT_USE))):
    turns = [t.model_dump() for t in body.messages]
    if turns[-1]["role"] != "user":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="The last message must be a question")
    # Claude needs turns to alternate; merge any back-to-back ones
    merged: list[dict] = []
    for t in turns:
        if merged and merged[-1]["role"] == t["role"]:
            merged[-1]["content"] += "\n\n" + t["content"]
        else:
            merged.append(t)
    if merged[0]["role"] != "user":
        merged = merged[1:]
    ask_limiter.check(f"ask:{actor.id}")
    try:
        return assistant.ask(db, merged)
    except HTTPException:
        raise
    except Exception as e:  # a clear message (with CORS headers) instead of a bare 500
        log.exception("assistant failed")
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Something went wrong answering that. Please try again.") from e
