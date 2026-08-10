import os

import pytest

# Keep the module-level repository in app.main off the filesystem during tests.
os.environ.setdefault("DATABASE_URL", ":memory:")

from app.connectors import demo_connectors
from app.state.repository import SQLiteRunRepository


@pytest.fixture
def repository():
    return SQLiteRunRepository(":memory:")


@pytest.fixture
def connectors():
    return demo_connectors()

