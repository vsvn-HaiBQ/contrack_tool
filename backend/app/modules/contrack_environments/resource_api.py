from fastapi import APIRouter, Depends, HTTPException

from app.dependencies import get_admin_user, get_current_user, require_menu_permission
from app.models import User
from .config import EnvironmentError, load_settings
from .resource_connections import CollectRequest, Kind, ResourceConnections, SaveConnection

router = APIRouter(prefix='/resources', tags=['contrack-resources'],
                   dependencies=[Depends(require_menu_permission('contrack_environments'))])


def service():
    try:
        return ResourceConnections(load_settings())
    except EnvironmentError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc


def call(operation):
    try:
        return operation()
    except EnvironmentError as exc:
        raise HTTPException(exc.status_code, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, detail='Resource connection storage is unavailable. Check the mounted runtime directory.') from exc


@router.get('')
def view(s=Depends(service), actor: User = Depends(get_current_user)):
    return call(lambda: s.view(editable=actor.role == 'admin'))


@router.put('/{resource}')
def save(resource: Kind, body: SaveConnection, s=Depends(service), actor: User = Depends(get_admin_user)):
    return call(lambda: s.save(resource, body, actor.username))


@router.post('/{resource}/collect')
def collect(resource: Kind, body: CollectRequest, s=Depends(service)):
    return call(lambda: s.collect(resource, body.revision))
