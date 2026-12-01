from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.deps import require_superadmin
from app.models import Office
from app.schemas import OfficeCreate, OfficeOut
from app.security import hash_password

router = APIRouter(prefix="/superadmin/offices", tags=["offices"], dependencies=[Depends(require_superadmin)])


@router.get("", response_model=list[OfficeOut])
def list_offices(db: Session = Depends(get_db)):
    return db.query(Office).order_by(Office.id).all()


@router.post("", response_model=OfficeOut, status_code=201)
def create_office(body: OfficeCreate, db: Session = Depends(get_db)):
    username = body.username.strip()
    name = body.name.strip()
    if not name or not username:
        raise HTTPException(400, "نام دفتر و نام کاربری را وارد کنید.")
    if username == settings.superadmin_username:
        raise HTTPException(409, "این نام کاربری برای سوپرادمین است.")
    office = Office(name=name, username=username, password_hash=hash_password(body.password))
    db.add(office)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "این نام کاربری قبلاً ثبت شده است.") from exc
    db.refresh(office)
    return office
