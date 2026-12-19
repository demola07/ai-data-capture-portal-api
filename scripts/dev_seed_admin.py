"""
Local development only: create a super admin to sign in with.
Email superadmin@ymr.test; password from DEV_ADMIN_PASSWORD (defaults to the
portal's documented demo password in ymr-counselling/src/auth/mockUsers.ts).
Refuses to run against Neon.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.config import settings  # noqa: E402

if "neon.tech" in settings.database_url or settings.is_production:
    sys.exit("dev_seed_admin.py is for local databases only")

from app import models, utils  # noqa: E402
from app.database import SessionLocal  # noqa: E402

EMAIL = "superadmin@ymr.test"
db = SessionLocal()
staff = db.query(models.Staff).filter_by(email=EMAIL).one_or_none()
if staff is None:
    staff = models.Staff(name="Local Super Admin", email=EMAIL, role=utils.Role.SUPERADMIN, status="active")
    staff.editions = [models.StaffEdition(edition=settings.CURRENT_EDITION)]
    db.add(staff)
staff.password = utils.hash(os.environ.get("DEV_ADMIN_PASSWORD", "CityTakers2026!"))
db.commit()
print(f"ready: {EMAIL}")
