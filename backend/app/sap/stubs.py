"""Placeholders for the real adapters.

They are intentionally empty. Which ECC interface is used (RFC/BAPI, SAP
Gateway OData, IDoc, extracts, middleware) is a discovery outcome that Eaton's
SAP team must confirm; see the SAP FI integration catalogue. Nothing here
guesses at function modules, services or fields.
"""
from __future__ import annotations

from .base import AdapterNotConfigured, FinanceReadPort


def _not_configured(name: str):
    def method(self, *args, **kwargs):
        raise AdapterNotConfigured(
            f"{type(self).__name__}.{name}: no approved SAP interface is configured. "
            "Set SAP_ADAPTER=mock or implement this adapter after discovery."
        )
    return method


def _stub(class_name: str, source: str) -> type:
    methods = {m: _not_configured(m) for m in FinanceReadPort.__abstractmethods__}
    methods.update(source_system=source, synthetic=False)
    return type(class_name, (FinanceReadPort,), methods)


EccFinanceAdapter = _stub("EccFinanceAdapter", "SAP ECC (on-premises)")
S4RiseFinanceAdapter = _stub("S4RiseFinanceAdapter", "SAP S/4HANA (RISE)")
