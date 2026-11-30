"""Plano de trabalho e acompanhamento dos cálculos (E18). O acesso ao projeto é conferido no middleware."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ...services import plans
from ..deps import get_session

router = APIRouter(tags=["planos"])


class PlanIn(BaseModel):
    name: str = ""
    items: list[dict] = Field(default_factory=list)


class PlanUpdate(BaseModel):
    name: str | None = None
    items: list[dict] | None = None


class DoneIn(BaseModel):
    done: bool


@router.get("/projects/{uid}/plans")
def list_plans(uid: str, s: Session = Depends(get_session)):
    return plans.list_plans(s, uid)


@router.post("/projects/{uid}/plans", status_code=201)
def create_plan(uid: str, body: PlanIn, request: Request, s: Session = Depends(get_session)):
    user = getattr(request.state, "user", None)
    return plans.create_plan(s, uid, body.model_dump(), user.user_uid if user else None)


@router.get("/projects/{uid}/plans/{plan}/status")
def plan_status(uid: str, plan: str, s: Session = Depends(get_session)):
    return plans.plan_status(s, uid, plan)


@router.put("/projects/{uid}/plans/{plan}")
def update_plan(uid: str, plan: str, body: PlanUpdate, s: Session = Depends(get_session)):
    return plans.update_plan(s, uid, plan, body.model_dump(exclude_none=True))


@router.post("/projects/{uid}/plans/{plan}/items/{index}/done")
def set_done(uid: str, plan: str, index: int, body: DoneIn, s: Session = Depends(get_session)):
    return plans.set_task_done(s, uid, plan, index, body.done)


@router.delete("/projects/{uid}/plans/{plan}", status_code=204)
def delete_plan(uid: str, plan: str, s: Session = Depends(get_session)):
    plans.delete_plan(s, uid, plan)
    return Response(status_code=204)
