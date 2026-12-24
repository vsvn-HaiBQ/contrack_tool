from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import Field
from typing import Literal

from app.dependencies import require_menu_permission
from app.models import User
from .catalog import StrictModel
from .config import EnvironmentError, load_settings
from .masked_service import MaskedDumpService

router = APIRouter(prefix='/masked-dumps', tags=['contrack-masked-dumps'])
ID = r'^\d{8}T\d{6}-[a-f0-9]{12}$'


def service():
    try:
        return MaskedDumpService(load_settings())
    except EnvironmentError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc


def call(operation):
    try:
        return operation()
    except EnvironmentError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, detail='Không truy cập được vùng lưu trữ môi trường masking.') from exc


class Scope(StrictModel):
    project_id: str = Field(min_length=1, max_length=200)
    branch_uuid: str = Field(min_length=1, max_length=200)


class Plan(StrictModel):
    environment_id: str = Field(pattern=ID)
    scopes: list[Scope] = Field(min_length=1, max_length=20)
    repository_mode: Literal['preserve', 'github_to_svn'] = 'preserve'


class Prepare(StrictModel):
    environment_id: str = Field(pattern=ID)
    plan_id: str = Field(pattern=ID)
    war_id: str = Field(min_length=1, max_length=120)


class Action(StrictModel):
    environment_id: str = Field(pattern=ID)


@router.get('')
def overview(offset: int = Query(default=0, ge=0), check_host: bool = False, s: MaskedDumpService = Depends(service)):
    return call(lambda: s.overview(offset, check_host))


@router.get('/jobs/{job_id}')
def job(job_id: str, s: MaskedDumpService = Depends(service)):
    return call(lambda: s.get_job(job_id))


@router.get('/environments/{environment_id}')
def environment(environment_id: str, s: MaskedDumpService = Depends(service)):
    return call(lambda: s.detail(environment_id))


@router.post('/import', status_code=202)
def import_dump(tasks: BackgroundTasks, file: UploadFile = File(...), name: str = Form(min_length=1, max_length=100),
                actor: User = Depends(require_menu_permission('contrack_environments')), s: MaskedDumpService = Depends(service)):
    try:
        state, lock = call(lambda: s.import_dump(file.file, file.filename or 'input.dump', name, actor.username))
        tasks.add_task(s.execute, state.copy(), lock)
        return state
    finally:
        file.file.close()


def enqueue(action, body, tasks, actor, s):
    state, lock = call(lambda: s.begin(action, body.model_dump(), actor.username))
    tasks.add_task(s.execute, state.copy(), lock)
    return state


@router.post('/plan', status_code=202)
def plan(body: Plan, tasks: BackgroundTasks, actor: User = Depends(require_menu_permission('contrack_environments')),
         s: MaskedDumpService = Depends(service)):
    return enqueue('plan', body, tasks, actor, s)


@router.post('/prepare', status_code=202)
def prepare(body: Prepare, tasks: BackgroundTasks, actor: User = Depends(require_menu_permission('contrack_environments')),
            s: MaskedDumpService = Depends(service)):
    return enqueue('prepare', body, tasks, actor, s)


@router.post('/activate', status_code=202)
def activate(body: Action, tasks: BackgroundTasks, actor: User = Depends(require_menu_permission('contrack_environments')),
             s: MaskedDumpService = Depends(service)):
    return enqueue('activate', body, tasks, actor, s)


@router.post('/rollback', status_code=202)
def rollback(body: Action, tasks: BackgroundTasks, actor: User = Depends(require_menu_permission('contrack_environments')),
             s: MaskedDumpService = Depends(service)):
    return enqueue('rollback', body, tasks, actor, s)
