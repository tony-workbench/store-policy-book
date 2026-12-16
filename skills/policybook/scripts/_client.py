"""Shared helper for the Store Policy Book skill scripts: an in-process client and structured JSON output."""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def client():
    """decisionkit.sdk.Client() in-process; falls back to the Policy Book alone if another product cannot load."""
    from decisionkit.sdk import Client
    try:
        return Client()
    except (ImportError, AttributeError, ValueError) as exc:
        from decisionkit.core.kit import Toolkit
        import decisionkit.policybook.service as service
        c = Client.__new__(Client)
        c.base_url, c.kit = None, Toolkit(os.environ.get("DK_HOME")).register(service.PRODUCT)
        c.token = c.kit.anonymous()["token"]
        sys.stderr.write(f"note: only the Store Policy Book registered ({exc})\n")
        return c


def call(c, method: str, path: str, payload: dict, purpose: str) -> dict:
    if c.kit:
        return c.kit.call(c.token, method, path, payload, purpose=purpose)
    if method == "GET":
        return c._http(method, path, None, {"X-Purpose": purpose}, payload)
    return c._http(method, path, payload, {"X-Purpose": purpose})


def lookup_view(r: dict) -> dict:
    """Structured output: each of the 8 field groups with status, value, quotes and their character ranges."""
    d = r["data"]
    fields = []
    for f in d.get("fields", []):
        fields.append({"group": f["group"], "label": f["label"], "status": f["status"], "status_text": f["status_text"],
                       "summary": f["summary"], "value": f["value"],
                       "quotes": [{"quote": e["quote"], "char_range": e.get("text_range"), "source": e.get("source")} for e in f.get("evidence", [])],
                       "review_reasons": f.get("review_reasons", [])})
    return {"merchant_id": d.get("merchant_id"), "merchant_name": d.get("merchant_name"), "query": d.get("query"),
            "status": r["status"], "status_text": d.get("status_text"), "record_version": d.get("record_version"),
            "effective_from": d.get("effective_from"), "effective_to": d.get("effective_to"),
            "effective_from_basis": d.get("effective_from_basis"), "reviewer": d.get("reviewer"), "source_url": d.get("source_url"),
            "fetched_at": d.get("fetched_at"), "fields": fields, "suggestions": d.get("suggestions"),
            "simulated": d.get("simulated"), "coverage_note": d.get("coverage_note"),
            "envelope": {k: r.get(k) for k in ("result_id", "status", "rule_version", "checked_at", "missing", "sources")}}


def emit(obj) -> None:
    print(json.dumps(obj, indent=2, default=str, ensure_ascii=True))


def run(fn) -> int:
    from decisionkit.core.kit import InputError
    try:
        emit(fn())
        return 0
    except InputError as exc:
        emit({"error": "input", "message": str(exc)})
        return 2
    except Exception as exc:   # refusals (paused, sign-in needed) as JSON
        emit({"error": type(exc).__name__, "message": str(exc)})
        return 3
