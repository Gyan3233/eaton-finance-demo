"""Financial close calculations: progress, overdue and blocked tasks, milestones, recurring bottlenecks."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from ..domain import CloseTask, period_bounds, prior_period
from ..rules import RuleSet
from ..sap.base import FinanceReadPort


def _progress(done: int, total: int) -> Decimal | None:
    return None if total == 0 else (Decimal(done) / total * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def evaluate_task(t: CloseTask, as_of: date, by_key: dict[str, CloseTask]) -> dict:
    """CL-STAT: a task is overdue when not completed and its due date is before the as-of date."""
    done = t.status == "completed"
    blocked_by = [k for k in t.depends_on if k in by_key and by_key[k].status != "completed"]
    return {"task_key": t.task_key, "name": t.name, "phase": t.phase, "owner_role": t.owner_role,
            "due_date": t.due_date, "status": t.status, "completed_on": t.completed_on,
            "is_reconciliation": t.is_reconciliation, "milestone": t.milestone, "depends_on": t.depends_on,
            "overdue": (not done) and t.due_date < as_of,
            "days_overdue": (as_of - t.due_date).days if (not done) and t.due_date < as_of else 0,
            "completed_late_days": (t.completed_on - t.due_date).days if done and t.completed_on and t.completed_on > t.due_date else 0,
            "blocked_by": [] if done else blocked_by,
            "ref": f"{t.company_code}/{t.fiscal_year}/P{t.period:02d}/{t.task_key}"}


def as_of_for(port: FinanceReadPort, fiscal_year: int, period: int) -> date:
    """Today for the open period; for earlier periods the day the following period's data ends is irrelevant, so today is used as well."""
    return port.today()


def status(port: FinanceReadPort, company_code: str, fiscal_year: int, period: int) -> dict:
    as_of = as_of_for(port, fiscal_year, period)
    tasks = port.close_tasks(company_code, fiscal_year, period)
    base = {"company_code": company_code, "fiscal_year": fiscal_year, "period": period, "as_of": as_of,
            "period_end": period_bounds(fiscal_year, period)[1]}
    if not tasks:
        return {**base, "data_available": False, "summary": None, "by_phase": [], "milestones": [], "tasks": [],
                "message": "No close-task data is available for this company code and period. Progress is not reported rather than assumed."}
    by_key = {t.task_key: t for t in tasks}
    rows = [evaluate_task(t, as_of, by_key) for t in tasks]
    count = lambda pred: sum(1 for r in rows if pred(r))
    summary = {"total": len(rows), "completed": count(lambda r: r["status"] == "completed"),
               "in_progress": count(lambda r: r["status"] == "in_progress"),
               "not_started": count(lambda r: r["status"] == "not_started"),
               "overdue": count(lambda r: r["overdue"]), "blocked": count(lambda r: r["blocked_by"]),
               "reconciliation_pending": count(lambda r: r["is_reconciliation"] and r["status"] != "completed")}
    summary["progress_pct"] = _progress(summary["completed"], summary["total"])
    phases, order = {}, []
    for r in rows:
        if r["phase"] not in phases:
            phases[r["phase"]] = {"phase": r["phase"], "total": 0, "completed": 0, "overdue": 0}
            order.append(r["phase"])
        ph = phases[r["phase"]]
        ph["total"] += 1
        ph["completed"] += r["status"] == "completed"
        ph["overdue"] += r["overdue"]
    for ph in phases.values():
        ph["progress_pct"] = _progress(ph["completed"], ph["total"])
    milestones = {}
    for r in rows:
        if r["milestone"]:
            m = milestones.setdefault(r["milestone"], {"milestone": r["milestone"], "due_date": r["due_date"], "tasks": [], "done": True, "completed_on": None})
            m["tasks"].append(r["task_key"])
            m["due_date"] = max(m["due_date"], r["due_date"])
            m["done"] = m["done"] and r["status"] == "completed"
            if r["completed_on"]:
                m["completed_on"] = max(m["completed_on"] or r["completed_on"], r["completed_on"])
    for m in milestones.values():
        m["status"] = ("achieved" if m["done"] and m["completed_on"] <= m["due_date"] else "achieved late" if m["done"]
                       else "missed" if m["due_date"] < as_of else "upcoming")
        if not m["done"]:
            m["completed_on"] = None
        del m["done"]
    return {**base, "data_available": True, "summary": summary, "by_phase": [phases[p] for p in order],
            "milestones": list(milestones.values()), "tasks": rows, "message": None}


def bottlenecks(port: FinanceReadPort, rules: RuleSet, company_code: str, fiscal_year: int, period: int) -> dict:
    """CL-BOT: tasks late (completed late or currently overdue) in at least N of the last M periods."""
    cfg = rules.resolve(company_code=company_code)["close"]
    lookback, min_late = cfg["bottleneck_lookback_periods"], cfg["bottleneck_min_late"]
    late: dict[str, list] = {}
    names: dict[str, str] = {}
    periods_with_data = []
    fy, p = fiscal_year, period
    for _ in range(lookback):
        st = status(port, company_code, fy, p)
        if st["data_available"]:
            periods_with_data.append(f"{fy}/P{p:02d}")
            for r in st["tasks"]:
                names[r["task_key"]] = r["name"]
                days = r["days_overdue"] or r["completed_late_days"]
                if days:
                    late.setdefault(r["task_key"], []).append({"period": f"{fy}/P{p:02d}", "days_late": days,
                                                               "state": "overdue now" if r["overdue"] else "completed late"})
        if (fy, p) in port.available_periods(company_code)[:1]:
            break
        fy, p = prior_period(fy, p)
    rows = [{"task_key": k, "name": names[k], "late_in_periods": len(v), "periods_checked": len(periods_with_data),
             "occurrences": sorted(v, key=lambda o: o["period"])}
            for k, v in late.items() if len(v) >= min_late]
    rows.sort(key=lambda r: -r["late_in_periods"])
    return {"lookback_periods": lookback, "min_late_periods": min_late, "periods_with_data": sorted(periods_with_data),
            "bottlenecks": rows}
