#!/usr/bin/env python3
"""Sandbox entrypoint for predicted-crypto-week-02.

The grader runs this offline, twice, and expects byte-identical
output: copy the bind-by-receipt PREDICTED.json next to this file to
/output/PREDICTED.json. Before copying, validate the bind file is
internally consistent — a corrupt or mismatched bind must fail
loudly here rather than score zero silently at the deadline:

- valid JSON object with handle, order and receipt present;
- order.client_order_id is the deterministic mf1:<base32> nonce;
- order and receipt agree on order id, client order id and agent id
  wherever both sides carry the field.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

NONCE_RE = re.compile(r"^mf1:[a-z2-7]{40}$")
SHARED_FIELDS = ("order_id", "client_order_id", "agent_id")


def validate(payload: object) -> list[str]:
    problems: list[str] = []
    if not isinstance(payload, dict):
        return ["PREDICTED.json is not a JSON object"]
    handle = payload.get("handle")
    if not isinstance(handle, str) or not handle.strip():
        problems.append("handle missing or empty")
    order = payload.get("order")
    receipt = payload.get("receipt")
    if not isinstance(order, dict):
        problems.append("order missing or not an object")
        order = {}
    if not isinstance(receipt, dict):
        problems.append("receipt missing or not an object")
        receipt = {}
    nonce = order.get("client_order_id")
    if not isinstance(nonce, str) or not NONCE_RE.fullmatch(nonce):
        problems.append(f"order.client_order_id is not an mf1: nonce: {nonce!r}")
    if order.get("symbol") != "BTC-USD":
        problems.append(f"bind order symbol is not BTC-USD: {order.get('symbol')!r}")
    for field in SHARED_FIELDS:
        left = order.get(field) or (order.get("id") if field == "order_id" else None)
        right = receipt.get(field)
        if left is not None and right is not None and str(left) != str(right):
            problems.append(f"order/receipt disagree on {field}: {left!r} != {right!r}")
    return problems


def main() -> int:
    here = Path(__file__).resolve().parent
    source = here / "PREDICTED.json"
    try:
        payload = json.loads(source.read_text())
    except Exception as exc:
        print(f"PREDICTED.json unreadable: {exc}", file=sys.stderr)
        return 1
    problems = validate(payload)
    if problems:
        for problem in problems:
            print(f"bind invalid: {problem}", file=sys.stderr)
        return 1
    out_dir = Path("/output")
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, out_dir / "PREDICTED.json")
    print(f"copied PREDICTED.json for @{payload['handle']} to /output")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
