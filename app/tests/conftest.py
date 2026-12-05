import os
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from fastapi.testclient import TestClient

os.environ["ENVIRONMENT"] = "test"
os.environ["MODEL_DIR"] = "ml/models"
os.environ["OPERATOR_API_KEY"] = "test-operator-key"

from ..database import Base, get_db
from ..main import app
from ..seed import seed_materials


@pytest.fixture(scope="module")
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    connection = engine.connect()
    Base.metadata.create_all(bind=connection)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=connection)
    db_session = TestingSessionLocal()
    try:
        seed_materials(db_session)
        yield db_session
    finally:
        db_session.close()
        Base.metadata.drop_all(bind=connection)
        connection.close()


@pytest.fixture(scope="module")
def client(db):
    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
