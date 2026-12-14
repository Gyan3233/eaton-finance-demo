"""Print the backend router's decision for a set of free-form questions, per demo user, as JSON.

Used by frontend/scripts/route-parity.mjs to prove the standalone demo routes questions exactly as the backend does.
Usage: python scripts/route_cases.py > cases.json
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

from app.agents.core import INTENTS, resolve
from app.security import User, demo_users
from app.tools import Services, reference_index
from tests.test_questions import QUESTIONS

EXTRA = ["inventory", "equity", "freight costs", "energy spend", "GR/IR clearing", "accrued liabilities", "anything about balance sheet reserves?",
         "who signs customer contracts", "account 999999", "show me document 9999999999", "status of gl99", "open items for V20004",
         "SYN Customer 30-06 position", "reverse document 1000000026", "can you clear these items for me", "What is the intercompany receivables balance?",
         "tell me about suspense", "how are we doing", "is revenue up", "what changed in cost centre 1020", "Which suppliers do we pay next week?"]
svc = Services.from_env()
questions = [q[0] for q in QUESTIONS] + [v[2] for v in INTENTS.values()] + EXTRA
cases = []
for uid, u in demo_users().items():
    user = User(uid, u["name"], u["role"], frozenset(u["company_codes"]))
    for cc, period in (("SY10", 11), ("SY20", 10), ("SY30", 9)):
        index = reference_index(svc, user, cc, 2026, period)
        for q in questions:
            cases.append({"user": uid, "company_code": cc, "period": period, "question": q, "expected": resolve(q, index)})
json.dump(cases, sys.stdout)
