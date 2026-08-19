import os
import sys
import tempfile
from pathlib import Path

os.environ["LOG_DIR"] = tempfile.mkdtemp()
os.environ["FLAKE_RATE"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from fastapi.testclient import TestClient

import app as app_module


@pytest.fixture
def client():
    return TestClient(app_module.app)
