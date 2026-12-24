from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db, office_id
from app.deps import require_admin
from app.services.kashano_sync import KashanoSettingsIn, KashanoStatus, delete_data, save_settings, start_sync, status


router = APIRouter(prefix="/admin/kashano", tags=["admin"], dependencies=[Depends(require_admin)])


@router.get("", response_model=KashanoStatus)
def get_kashano(db: Session = Depends(get_db)) -> KashanoStatus:
    return status(office_id(db))


@router.put("/settings", response_model=KashanoStatus)
def put_kashano(body: KashanoSettingsIn, db: Session = Depends(get_db)) -> KashanoStatus:
    return save_settings(office_id(db), body)


@router.post("/sync", response_model=KashanoStatus)
async def sync_kashano(db: Session = Depends(get_db)) -> KashanoStatus:
    return await start_sync(office_id(db))


@router.delete("/data", response_model=KashanoStatus)
def remove_kashano_data(db: Session = Depends(get_db)) -> KashanoStatus:
    return delete_data(office_id(db))
