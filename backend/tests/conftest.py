import os
import sys
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ["AUTH_MODE"] = "demo"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from app.audit import AuditStore
from app.llm import MockProvider
from app.rules import RuleSet
from app.sap.mock import MockFinanceAdapter
from app.security import User
from app.tools import Services
from tests.fixture_port import TEST_RULES, FixturePort


@pytest.fixture(scope="session")
def fx():
    return FixturePort()


@pytest.fixture(scope="session")
def rules():
    return RuleSet(TEST_RULES)


@pytest.fixture(scope="session")
def mock_port():
    return MockFinanceAdapter()


@pytest.fixture()
def svc(mock_port):
    return Services(mock_port, RuleSet.load(), AuditStore("sqlite:///:memory:"), MockProvider())


@pytest.fixture()
def fx_svc(fx, rules):
    return Services(fx, rules, AuditStore("sqlite:///:memory:"), MockProvider())


def user(role="Finance Analyst", ccs=("SY10", "SY20", "SY30", "T100", "T200"), uid="tester"):
    return User(uid, "Tester", role, frozenset(ccs))


@pytest.fixture()
def analyst():
    return user()
