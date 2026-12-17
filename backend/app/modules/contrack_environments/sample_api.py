from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from pydantic import Field

from app.dependencies import require_menu_permission
from app.models import User
from .catalog import StrictModel
from .config import EnvironmentError, load_settings
from .sample_service import SampleService
from .customer_profile import MAX_ZIP_BYTES

router = APIRouter(prefix='/data-samples', tags=['contrack-data-samples'])


def service():
    try:
        return SampleService(load_settings())
    except EnvironmentError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc


def call(operation):
    try:
        return operation()
    except EnvironmentError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, detail='Sample storage is unavailable; check host permissions.') from exc


class ImportProfile(StrictModel):
    profile: dict


class ImportCSV(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    content: str = Field(min_length=1, max_length=1_000_000)


class Preview(StrictModel):
    profile_id: str = Field(max_length=60)
    scale: float = Field(default=100, gt=0, le=1000, allow_inf_nan=False)
    seed: int = Field(default=1, ge=0, le=2147483647)


class Build(StrictModel):
    preview_id: str = Field(pattern=r'^\d{8}T\d{6}-[a-f0-9]{12}$')


class ParentTarget(StrictModel):
    schema_name: str = Field(alias='schema', pattern=r'^[A-Za-z_][A-Za-z0-9_$]{0,62}$')
    table: str = Field(pattern=r'^[A-Za-z_][A-Za-z0-9_$]{0,62}$')
    rows: int = Field(strict=True, ge=1, le=1_000_000_000)


class ParentTargets(StrictModel):
    preview_id: str = Field(pattern=r'^\d{8}T\d{6}-[a-f0-9]{12}$')
    targets: list[ParentTarget] = Field(min_length=1, max_length=100)


class DatasetAction(StrictModel):
    dataset_id: str = Field(pattern=r'^\d{8}T\d{6}-[a-f0-9]{12}$')


class ScopeMapping(StrictModel):
    project: str = Field(min_length=1, max_length=200)
    branch: str = Field(max_length=200)
    target_project: str = Field(min_length=1, max_length=200)
    target_branch: str = Field(max_length=200)


class ScopeMappings(StrictModel):
    preview_id: str = Field(pattern=r'^\d{8}T\d{6}-[a-f0-9]{12}$')
    mappings: list[ScopeMapping] = Field(min_length=1, max_length=20)


@router.get('')
def overview(s: SampleService = Depends(service)):
    return call(s.overview)


@router.get('/jobs/{job_id}')
def get_job(job_id: str, s: SampleService = Depends(service)):
    def operation():
        s.enabled()
        return s.get_job(job_id)
    return call(operation)


@router.post('/profiles')
def import_profile(body: ImportProfile, actor: User = Depends(require_menu_permission('contrack_environments')),
                   s: SampleService = Depends(service)):
    return call(lambda: s.remember_input(s.import_profile(body.profile, actor.username)))


@router.post('/profiles/csv')
def import_csv(body: ImportCSV, actor: User = Depends(require_menu_permission('contrack_environments')),
               s: SampleService = Depends(service)):
    return call(lambda: s.import_csv(body.content, body.name, actor.username))


@router.post('/profiles/parent-targets')
def set_parent_targets(body: ParentTargets, actor: User = Depends(require_menu_permission('contrack_environments')),
                       s: SampleService = Depends(service)):
    return call(lambda: s.set_parent_targets(body.preview_id, [t.model_dump(by_alias=True) for t in body.targets], actor.username))


@router.post('/profiles/scope-mappings')
def set_scope_mappings(body: ScopeMappings, actor: User = Depends(require_menu_permission('contrack_environments')),
                       s: SampleService = Depends(service)):
    return call(lambda: s.set_scope_mappings(body.preview_id, [m.model_dump() for m in body.mappings], actor.username))


@router.post('/profiles/zip')
async def import_zip(file: UploadFile = File(...), schema_version: str | None = Form(default=None, max_length=100),
                     actor: User = Depends(require_menu_permission('contrack_environments')),
                     s: SampleService = Depends(service)):
    try:
        content = await file.read(MAX_ZIP_BYTES + 1)
        # Discard client-supplied paths; the display name is never used as a filesystem path.
        name = (file.filename or 'Customer collection').replace('\\', '/').rsplit('/', 1)[-1]
        name = name.removesuffix('.zip').removesuffix('.ZIP').strip()[:100] or 'Customer collection'
        return call(lambda: s.import_zip(content, name, schema_version, actor.username))
    finally:
        await file.close()


def enqueue(action, body, tasks, actor, s):
    state, lock = call(lambda: s.begin(action, body.model_dump(), actor.username))
    tasks.add_task(s.execute, state.copy(), lock)
    return state


@router.post('/preview', status_code=202)
def preview(body: Preview, tasks: BackgroundTasks, actor: User = Depends(require_menu_permission('contrack_environments')),
            s: SampleService = Depends(service)):
    return enqueue('preview', body, tasks, actor, s)


@router.post('/build', status_code=202)
def build(body: Build, tasks: BackgroundTasks, actor: User = Depends(require_menu_permission('contrack_environments')),
          s: SampleService = Depends(service)):
    return enqueue('build', body, tasks, actor, s)


@router.post('/validate', status_code=202)
def validate(body: DatasetAction, tasks: BackgroundTasks, actor: User = Depends(require_menu_permission('contrack_environments')),
             s: SampleService = Depends(service)):
    return enqueue('validate', body, tasks, actor, s)


@router.post('/activate', status_code=202)
def activate(body: DatasetAction, tasks: BackgroundTasks, actor: User = Depends(require_menu_permission('contrack_environments')),
             s: SampleService = Depends(service)):
    return enqueue('activate', body, tasks, actor, s)


@router.post('/publish', status_code=202)
def publish(body: DatasetAction, tasks: BackgroundTasks, actor: User = Depends(require_menu_permission('contrack_environments')),
            s: SampleService = Depends(service)):
    return enqueue('publish', body, tasks, actor, s)
