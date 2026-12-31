"""登记 113。固定模板与动作，独立于外部站点、真实数据和业务执行。"""
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.fixtures import batches
from app.fixtures.recipes import CATALOG
from app.reports.worksheet import _ProjectID, _SheetID, _Scope, _InputRoute

router = APIRouter(prefix="/fixtures", route_class=_InputRoute)


class FixtureStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: _ProjectID
    preparation_id: _ProjectID
    edit_token: str = Field(pattern="^[0-9a-f]{64}$")
    recipe: str | None = None
    request_id: str = Field(pattern="^[0-9a-f]{32}$")
    exclusive: StrictBool = False
    exercise_clean: StrictBool = False

    @field_validator("recipe")
    @classmethod
    def known(cls, key):
        if key is not None and key not in CATALOG:
            raise ValueError("请选择已有的数据模板")
        return key


class FixtureAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: _ProjectID
    revision: StrictInt = Field(ge=1, le=2**31 - 1)
    token: str = Field(pattern="^[0-9a-f]{64}$")
    action: Literal["exercise", "interrupt", "restore", "cleanup", "exercise_clean"]
    owner: str | None = Field(default=None, pattern="^[0-9a-f]{32}$")
    release_abandoned: StrictBool = False


@router.get("")
def list_batches(
    project_id: int = Query(0, ge=-1, lt=2**63),
    active: bool = False,
    page: int = Query(1, ge=1, lt=2**31),
    db: Session = Depends(get_db),
):
    return batches.listing(db, project_id, active, page)


@router.get("/plans/{rid}")
def fixture_plan(rid: _SheetID, project_id: _Scope, db: Session = Depends(get_db)):
    return batches.plan(db, project_id, rid)


@router.post("")
def start_fixture(payload: FixtureStart, db: Session = Depends(get_db)):
    return batches.create(db, payload)


@router.get("/{bid}")
def fixture_detail(bid: _SheetID, project_id: _Scope, db: Session = Depends(get_db)):
    return batches.read(db, project_id, bid)


@router.get("/{bid}/data")
def fixture_data(
    response: Response, bid: _SheetID, project_id: _Scope, revision: _Scope, db: Session = Depends(get_db)
):
    response.headers["Cache-Control"] = "no-store"
    return batches.dataset(db, project_id, bid, revision)


@router.post("/{bid}/actions")
def fixture_action(bid: _SheetID, payload: FixtureAction, db: Session = Depends(get_db)):
    return batches.act(db, bid, payload)
