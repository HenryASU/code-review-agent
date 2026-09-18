import shutil
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parents[1] / "eval" / "fixtures"


@pytest.fixture
def shop(tmp_path) -> Path:
    dst = tmp_path / "shop"
    shutil.copytree(FIXTURES / "shop", dst)
    return dst


@pytest.fixture
def physics(tmp_path) -> Path:
    dst = tmp_path / "physics"
    shutil.copytree(FIXTURES / "physics", dst)
    return dst
