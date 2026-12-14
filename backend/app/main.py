"""HTTP API for the Finance AI Agent Suite. Read-only: there is no endpoint that changes SAP data."""
from __future__ import annotations

import base64
import hmac
import os
from functools import lru_cache
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from .agents.core import AGENTS, ask, sample_questions
from .security import ROLE_TOOLS, AuthError, User, authenticate, authorise
from .sap.mock import PLANTED_SCENARIOS
from .tools import Services, ToolError, execute, manifest

app = FastAPI(title="Finance AI Agent Suite", version="0.1.0",
              description="ECC-first finance agents: GL and reconciliation, financial close, cash flow. Read-only.")
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(","),
                   allow_methods=["GET", "POST"], allow_headers=["*"])

# Optional shared sign-in for a hosted demo (HTTP Basic). Off unless FINANCE_SITE_PASSWORD is set.
# It only keeps strangers out; it does not replace the per-user role checks or a real identity provider.
SITE_USER = os.environ.get("FINANCE_SITE_USER", "demo")
SITE_PASSWORD = os.environ.get("FINANCE_SITE_PASSWORD", "")


@app.middleware("http")
async def site_password(request: Request, call_next):
    if not SITE_PASSWORD or request.url.path == "/health":
        return await call_next(request)
    ok = False
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "basic":
        try:
            user, _, pw = base64.b64decode(token).decode("utf-8").partition(":")
            ok = hmac.compare_digest(user.encode(), SITE_USER.encode()) & hmac.compare_digest(pw.encode(), SITE_PASSWORD.encode())
        except Exception:
            ok = False
    if not ok:
        return Response(status_code=401, content="Sign-in required.",
                        headers={"WWW-Authenticate": 'Basic realm="Finance AI Agent Suite demo"'})
    return await call_next(request)


@lru_cache
def services() -> Services:
    return Services.from_env()


def current_user(request: Request) -> User:
    return authenticate(request.headers)


@app.exception_handler(AuthError)
async def auth_error(_, e: AuthError):
    return JSONResponse(status_code=e.status, content={"error": {"code": e.code, "message": e.message}})


@app.exception_handler(ToolError)
async def tool_error(_, e: ToolError):
    return JSONResponse(status_code=e.status, content={"error": {"code": e.code, "message": e.message}})


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=500)
    company_code: str
    fiscal_year: int
    period: int
    intent: str | None = None


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    company_code: str
    fiscal_year: int
    period: int = Field(ge=1, le=16)
    exception_id: str = Field(min_length=3, max_length=40)
    decision: str = Field(pattern="^(explained|follow_up)$")
    note: str = Field(default="", max_length=1000)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/v1/meta")
def meta(user: User = Depends(current_user), svc: Services = Depends(services)):
    ccs = [c for c in svc.port.company_codes() if c.code in user.company_codes]
    return {"user": {"id": user.user_id, "name": user.name, "role": user.role},
            "data_label": svc.data_label, "source_system": svc.port.source_system, "today": svc.port.today().isoformat(),
            "rules_version": svc.rules.version, "rules_status": svc.rules.config.get("status"),
            "company_codes": [{"code": c.code, "name": c.name, "currency": c.currency, "country": c.country,
                               "periods": [{"fiscal_year": fy, "period": p} for fy, p in svc.port.available_periods(c.code)]} for c in ccs],
            "agents": AGENTS, "sample_questions": sample_questions(), "model_provider": svc.llm.name,
            "permissions": sorted(ROLE_TOOLS.get(user.role, set()))}


@app.get("/api/v1/tools")
def tools(user: User = Depends(current_user), svc: Services = Depends(services)):
    """Tool contracts, the role matrix and, for the mock adapter only, the scenarios planted in the synthetic data."""
    return {"tools": manifest(), "roles": {r: sorted(t) for r, t in ROLE_TOOLS.items()},
            "planted_scenarios": PLANTED_SCENARIOS if svc.port.source_system.upper().startswith("MOCK") or os.environ.get("SAP_ADAPTER", "mock") == "mock" else None}


def _view(svc: Services, user: User, permission: str, company_code: str | None = None) -> None:
    """Authorise a governance view and write a refusal to the audit log, as tool calls do."""
    try:
        authorise(user, permission)
    except AuthError as e:
        svc.audit.record(user_id=user.user_id, role=user.role, action="view", name=permission, company_code=company_code,
                         inputs={}, status="denied", error_code=e.code, rules_version=svc.rules.version,
                         source_system=svc.port.source_system, data_label=svc.data_label)
        raise


@app.post("/api/v1/tools/{name}")
def run_tool(name: str, payload: dict, user: User = Depends(current_user), svc: Services = Depends(services)):
    return execute(svc, user, name, payload)


@app.post("/api/v1/agents/ask")
def agent_ask(req: AskRequest, user: User = Depends(current_user), svc: Services = Depends(services)):
    return ask(svc, user, req.question, req.company_code, req.fiscal_year, req.period, req.intent)


@app.get("/api/v1/rules")
def rules(company_code: str, user: User = Depends(current_user), svc: Services = Depends(services)):
    _view(svc, user, "view_rules", company_code[:8])
    return {"version": svc.rules.version, "status": svc.rules.config.get("status"),
            "resolved": svc.rules.resolve(company_code=company_code), "intercompany_pairs": svc.rules.intercompany_pairs}


@app.get("/api/v1/audit")
def audit(limit: int = 100, user: User = Depends(current_user), svc: Services = Depends(services)):
    _view(svc, user, "view_audit_log")
    return {"records": svc.audit.recent(min(limit, 500))}


@app.get("/api/v1/reviews")
def list_reviews(company_code: str, fiscal_year: int, period: int, user: User = Depends(current_user), svc: Services = Depends(services)):
    authorise(user, "get_financial_exceptions", company_code)
    return {"reviews": svc.audit.reviews(company_code, fiscal_year, period)}


@app.post("/api/v1/reviews")
def record_review(req: ReviewRequest, user: User = Depends(current_user), svc: Services = Depends(services)):
    """Record a person's review of an exception. This is a note in the platform; nothing is changed in SAP."""
    base = {"user_id": user.user_id, "role": user.role, "action": "review", "name": "record_exception_review",
            "company_code": req.company_code[:8], "fiscal_year": req.fiscal_year, "period": req.period,
            "inputs": req.model_dump(), "rules_version": svc.rules.version, "source_system": svc.port.source_system,
            "data_label": svc.data_label}
    try:
        authorise(user, "record_exception_review", req.company_code)
    except AuthError as e:
        svc.audit.record(**base, status="denied", error_code=e.code)
        raise
    known = {e["id"] for e in execute(svc, user, "get_financial_exceptions",
                                      {"company_code": req.company_code, "fiscal_year": req.fiscal_year, "period": req.period})["result"]["exceptions"]}
    if req.exception_id not in known:
        svc.audit.record(**base, status="invalid", error_code="unknown_exception")
        raise ToolError(404, "unknown_exception", f"No open exception {req.exception_id} in this scope.")
    rec = svc.audit.add_review(company_code=req.company_code, fiscal_year=req.fiscal_year, period=req.period,
                               exception_id=req.exception_id, decision=req.decision, note=req.note,
                               user_id=user.user_id, role=user.role)
    svc.audit.record(**base, status="ok", result=rec)
    return rec


class RateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currency: str = Field(pattern="^[A-Z]{3}$")
    fiscal_year: int = Field(ge=1990, le=2100)
    period: int = Field(ge=1, le=16)
    rate_type: str = Field(pattern="^(closing|average)$")
    rate: Decimal = Field(gt=0, lt=1_000_000, max_digits=18, decimal_places=6)


@app.get("/api/v1/exchange-rates")
def exchange_rates(user: User = Depends(current_user), svc: Services = Depends(services)):
    """Maintained period rates to the reporting currency (closing and average). Used for the reporting-currency
    columns only; ledger amounts are never altered."""
    return svc.audit.exchange_rates()


@app.put("/api/v1/exchange-rates")
def maintain_exchange_rate(req: RateRequest, user: User = Depends(current_user), svc: Services = Depends(services)):
    base = {"user_id": user.user_id, "role": user.role, "action": "config", "name": "maintain_exchange_rates",
            "fiscal_year": req.fiscal_year, "period": req.period,
            "inputs": {"currency": req.currency, "rate_type": req.rate_type, "rate": str(req.rate)},
            "rules_version": svc.rules.version, "source_system": svc.port.source_system, "data_label": svc.data_label}
    try:
        authorise(user, "maintain_exchange_rates")
    except AuthError as e:
        svc.audit.record(**base, status="denied", error_code=e.code)
        raise
    if req.currency == svc.audit.exchange_rates()["reporting_currency"]:
        svc.audit.record(**base, status="invalid", error_code="invalid_input")
        raise ToolError(400, "invalid_input", "The reporting currency itself has no rate.")
    out = svc.audit.set_exchange_rate(req.currency, req.fiscal_year, req.period, req.rate_type, str(req.rate), user.user_id)
    svc.audit.record(**base, status="ok", result=out)
    return out


# Hosted single-service mode: serve the built workspace (frontend/dist) from the same origin as the API.
# Registered last so it never shadows an API route. Off unless FRONTEND_DIST points at a build.
_dist = os.environ.get("FRONTEND_DIST")
if _dist and (Path(_dist) / "index.html").is_file():
    app.mount("/", StaticFiles(directory=_dist, html=True), name="workspace")
