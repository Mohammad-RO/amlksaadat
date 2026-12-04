from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.database import get_db, write_transaction
from app.models import Office, OfficeAdminAccess, SuperadminAuditEvent
from app.schemas import OfficeAdminPhones, OfficeCreate, OfficeOut, OfficeUpdate
from app.services.superadmin import require_superadmin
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
def create_office(body: OfficeCreate, actor: str = Depends(require_superadmin), db: Session = Depends(get_db)):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "نام دفتر را وارد کنید.")
    phones = _normalize_admin_phones(body.admin_phones)
    office = Office(
        name=name, admin_access=[OfficeAdminAccess(phone=phone) for phone in sorted(phones)],
        description_template_enabled=body.description_template_enabled,
    )
    db.add(office)
    db.flush()
    db.add(SuperadminAuditEvent(actor=actor, action="office_created", office_id=office.id))
    db.commit()
    return office


def _update_office(
    office_id: int, phones: set[str], actor: str, db: Session,
    *, name: str | None = None, description_template_enabled: bool | None = None,
) -> Office:
    with write_transaction(db):
        office = db.scalar(
            select(Office)
            .where(Office.id == office_id)
            .options(selectinload(Office.admin_access))
            .with_for_update()
        )
        if office is None:
            raise HTTPException(404, "دفتر پیدا نشد.")
        if name is not None and office.name != name:
            office.name = name
            db.add(SuperadminAuditEvent(actor=actor, action="office_renamed", office_id=office.id))
        if description_template_enabled is not None and office.description_template_enabled != description_template_enabled:
            office.description_template_enabled = description_template_enabled
            db.add(SuperadminAuditEvent(actor=actor, action="office_template_access_updated", office_id=office.id))
        existing = {access.phone: access for access in office.admin_access}
        if phones != existing.keys():
            office.admin_access = [existing.get(phone) or OfficeAdminAccess(phone=phone) for phone in sorted(phones)]
            db.add(SuperadminAuditEvent(actor=actor, action="office_admin_phones_updated", office_id=office.id))
    return office


@router.put("/{office_id}", response_model=OfficeOut)
def update_office(
    office_id: int, body: OfficeUpdate, actor: str = Depends(require_superadmin), db: Session = Depends(get_db),
):
    name = body.name.strip()
    if not name:
        raise HTTPException(400, "نام دفتر را وارد کنید.")
    return _update_office(
        office_id, _normalize_admin_phones(body.admin_phones), actor, db,
        name=name, description_template_enabled=body.description_template_enabled,
    )


@router.put("/{office_id}/admin-phones", response_model=OfficeOut)
def update_office_admin_phones(
    office_id: int, body: OfficeAdminPhones, actor: str = Depends(require_superadmin), db: Session = Depends(get_db),
):
    return _update_office(office_id, _normalize_admin_phones(body.admin_phones), actor, db)
