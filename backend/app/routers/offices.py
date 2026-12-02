from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.database import get_db, write_transaction
from app.deps import require_superadmin
from app.models import Office, OfficeAdminAccess
from app.schemas import OfficeAdminPhones, OfficeCreate, OfficeOut
from app.utils import normalize_registered_mobile

router = APIRouter(prefix="/superadmin/offices", tags=["offices"], dependencies=[Depends(require_superadmin)])


@router.get("", response_model=list[OfficeOut])
def list_offices(db: Session = Depends(get_db)):
    return db.scalars(select(Office).options(selectinload(Office.admin_access)).order_by(Office.id)).all()


def _normalize_admin_phones(phones: list[str]) -> set[str]:
    try:
        return {normalize_registered_mobile(phone) for phone in phones}
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc


@router.post("", response_model=OfficeOut, status_code=201)
def create_office(body: OfficeCreate, db: Session = Depends(get_db)):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "نام دفتر را وارد کنید.")
    phones = _normalize_admin_phones(body.admin_phones)
    office = Office(name=name, admin_access=[OfficeAdminAccess(phone=phone) for phone in sorted(phones)])
    db.add(office)
    db.commit()
    return office


@router.put("/{office_id}/admin-phones", response_model=OfficeOut)
def update_office_admin_phones(office_id: int, body: OfficeAdminPhones, db: Session = Depends(get_db)):
    phones = _normalize_admin_phones(body.admin_phones)
    with write_transaction(db):
        office = db.scalar(
            select(Office)
            .where(Office.id == office_id)
            .options(selectinload(Office.admin_access))
            .with_for_update()
        )
        if office is None:
            raise HTTPException(404, "دفتر پیدا نشد.")
        existing = {access.phone: access for access in office.admin_access}
        office.admin_access = [existing.get(phone) or OfficeAdminAccess(phone=phone) for phone in sorted(phones)]
    return office
