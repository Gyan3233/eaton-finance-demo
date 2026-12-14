"""Configurable business rules.

Rules are data, not code. `resolve` merges the defaults with every override
whose `match` keys all equal the context (company_code, currency,
fiscal_year, period), in file order. Nothing in the calculation code holds a
threshold or a materiality value.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("default_rules.json")
MATCH_KEYS = ("company_code", "currency", "fiscal_year", "period")


def _merge(base: dict, patch: dict) -> dict:
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = copy.deepcopy(v)
    return base


class RuleSet:
    def __init__(self, config: dict):
        self.config = config
        self.version = config.get("version", "unversioned")

    @classmethod
    def load(cls, path: str | os.PathLike | None = None) -> "RuleSet":
        path = path or os.environ.get("RULES_PATH") or DEFAULT_PATH
        return cls(json.loads(Path(path).read_text()))

    def resolve(self, **context) -> dict:
        unknown = set(context) - set(MATCH_KEYS)
        if unknown:
            raise ValueError(f"unknown rule context keys: {sorted(unknown)}")
        out = copy.deepcopy(self.config["defaults"])
        for ov in self.config.get("overrides", []):
            if all(context.get(k) == v for k, v in ov["match"].items()):
                _merge(out, ov["set"])
        return out

    @property
    def intercompany_pairs(self) -> list[dict]:
        return self.config.get("intercompany_pairs", [])
