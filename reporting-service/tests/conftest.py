import os
from secrets import token_hex
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from jose import jwt
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

os.environ.update(DATABASE_URL="postgresql+asyncpg://localhost/unused",
                  JWT_SECRET_KEY=token_hex(32), WALLET_SERVICE_BASE_URL="http://wallet.invalid",
                  TRANSACTION_SERVICE_BASE_URL="http://transaction.invalid")

from app.main import app
from app.db.base import Base
from app.db.session import get_db


def headers():
    token = jwt.encode(dict(sub=str(uuid4()), type="access", iss="auth-service",
                            aud="fintech-platform", exp=4102444800), os.environ["JWT_SECRET_KEY"])
    return {"Authorization": "Bearer " + token}


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        db = AsyncMock()
        db.add = session.add
        for key in ("execute", "scalars", "commit", "get"):
            setattr(db, key, AsyncMock(side_effect=getattr(session, key)))
        app.dependency_overrides[get_db] = lambda: db
        try:
            with TestClient(app) as client:
                yield client
        finally:
            app.dependency_overrides.clear()
    engine.dispose()
