"""YMR editions (years). Public: the portal's year switcher and the landing page read them."""
from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..staff_schemas import EditionOut

router = APIRouter(tags=["Editions"])


@router.get("/editions", response_model=list[EditionOut])
def list_editions(db: Session = Depends(get_db)):
    return list(db.scalars(select(models.Edition).order_by(models.Edition.year.desc())))
