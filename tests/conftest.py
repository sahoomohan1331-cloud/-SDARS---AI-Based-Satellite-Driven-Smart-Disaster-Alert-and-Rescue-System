import os
from pathlib import Path

os.environ.setdefault("JWT_SECRET", "pytest-secret-not-for-prod-32bytes-minimum!")
_DEFAULT_TEST_DB = (Path(__file__).resolve().parents[1] / "sdars_database.db").as_posix()
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_DEFAULT_TEST_DB}")
os.environ.setdefault("DATABASE_URL_UNPOOLED", "")

from datetime import datetime, timedelta, timezone  # noqa: E402
import jwt  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture
def operator_headers():
    """Return Authorization header dict with a valid operator JWT."""
    payload = {
        "sub": "1",
        "email": "test@example.com",
        "role": "operator",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        "iat": datetime.now(timezone.utc),
    }
    token = jwt.encode(payload, os.environ["JWT_SECRET"], algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin_headers():
    """Return Authorization header dict with a valid admin JWT."""
    payload = {
        "sub": "99",
        "email": "admin@orion.local",
        "role": "admin",
        "exp": datetime.now(timezone.utc) + timedelta(minutes=30),
        "iat": datetime.now(timezone.utc),
    }
    token = jwt.encode(payload, os.environ["JWT_SECRET"], algorithm="HS256")
    return {"Authorization": f"Bearer {token}"}
