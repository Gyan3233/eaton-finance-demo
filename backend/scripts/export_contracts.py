"""Freeze tool contracts: input schemas plus result schemas inferred across the whole synthetic data set.

Usage: python scripts/export_contracts.py   (writes contracts/tool_contracts.json)
Run it deliberately when a contract change is intended, bump `contract_version`, and tell consumers.
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

from app.contracts import infer, merge
from app.security import User
from app.tools import TOOLS, Services, execute, manifest

svc = Services.from_env()
user = User("contract-export", "Contract export", "Finance Analyst", frozenset(c.code for c in svc.port.company_codes()))
schemas = {}
for cc in svc.port.company_codes():
    for fy, p in svc.port.available_periods(cc.code):
        base = {"company_code": cc.code, "fiscal_year": fy, "period": p}
        for name in TOOLS:
            if name == "get_accounting_document":
                doc = svc.port.doc_headers(cc.code, fy, p)[0].doc_no
                res = execute(svc, user, name, {"company_code": cc.code, "fiscal_year": fy, "doc_no": doc})["result"]
            else:
                res = execute(svc, user, name, base)["result"]
            schemas[name] = merge(schemas.get(name), infer(res))
out = {"contract_version": "0.1.0", "note": "decimal-string = exact decimal amount serialised as a string; date = ISO 8601 date.",
       "tools": [{**m, "result_schema": schemas[m["name"]]} for m in manifest()]}
path = ROOT / "contracts" / "tool_contracts.json"
path.parent.mkdir(exist_ok=True)
path.write_text(json.dumps(out, indent=1))
print(f"wrote {path} ({len(out['tools'])} tools)")
