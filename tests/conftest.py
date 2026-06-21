import pytest

from podscan.db import build_session_factory


@pytest.fixture
def db_session(tmp_path):
    factory = build_session_factory(f"sqlite:///{tmp_path / 'test.db'}")
    with factory() as session:
        yield session

