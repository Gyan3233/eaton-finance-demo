"""Frozen result schemas for the tool contracts.

`infer` derives a structural schema from real tool results; `conforms` checks a
result against a frozen schema. The frozen file (contracts/tool_contracts.json)
is what a Joule skill, an MCP server or the O2C/P2P teams integrate against, so
a test fails if an implementation change breaks it.
"""
from __future__ import annotations

import re

_DEC = re.compile(r"^-?\d+(\.\d+)?$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def infer(v) -> dict:
    if v is None:
        return {"type": ["null"]}
    if isinstance(v, bool):
        return {"type": ["boolean"]}
    if isinstance(v, int):
        return {"type": ["integer"]}
    if isinstance(v, str):
        return {"type": ["decimal-string" if _DEC.match(v) else "date" if _DATE.match(v) else "string"]}
    if isinstance(v, list):
        item = None
        for x in v:
            item = merge(item, infer(x))
        return {"type": ["array"], "items": item}
    if isinstance(v, dict):
        return {"type": ["object"], "properties": {k: infer(x) for k, x in v.items()}}
    raise TypeError(type(v))


def merge(a: dict | None, b: dict | None) -> dict | None:
    if a is None or b is None:
        return a or b
    types = sorted(set(a["type"]) | set(b["type"]))
    if "string" in types:                      # free text may look like a number or a date
        types = [t for t in types if t not in ("decimal-string", "date")]
    out = {"type": types}
    if "items" in a or "items" in b:
        out["items"] = merge(a.get("items"), b.get("items"))
    if "properties" in a or "properties" in b:
        pa, pb = a.get("properties", {}), b.get("properties", {})
        out["properties"] = {k: merge(pa.get(k), pb.get(k)) for k in sorted(set(pa) | set(pb))}
    return out


def conforms(v, schema: dict, path: str = "result") -> list[str]:
    """Return a list of violations: unknown fields or values of a type the contract does not allow."""
    got = infer(v)["type"][0]
    allowed = set(schema["type"])
    if "string" in allowed:
        allowed |= {"decimal-string", "date"}
    if got not in allowed:
        return [f"{path}: {got} not in {sorted(schema['type'])}"]
    errs = []
    if got == "array" and schema.get("items"):
        for i, x in enumerate(v[:50]):
            errs += conforms(x, schema["items"], f"{path}[{i}]")
    if got == "object" and "properties" in schema:
        for k, x in v.items():
            if k not in schema["properties"]:
                errs.append(f"{path}.{k}: field not in contract")
            else:
                errs += conforms(x, schema["properties"][k], f"{path}.{k}")
    return errs
