#!/usr/bin/env python3
"""Bind-by-receipt for predicted-crypto-week-02 (Vortex Calm Current).

Derives the deterministic mf1: nonce from (competition slug, make.fun
account id, predicted.gg agent id), places one far-below-touch
resting BTC-USD limit buy carrying the nonce as client_order_id
(that order never fills, so it adds no fill to the record), and
writes PREDICTED.json {handle, order, receipt} at the repo root.

Env: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE; optional PREDICTED_API_URL, COMPETITION_SLUG.
The API key comes from the environment only, never from a file in
this repository.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import urllib.request
from pathlib import Path

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
SLUG = os.environ.get("COMPETITION_SLUG", "predicted-crypto-week-02")


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(preimage.encode()).digest()
    encoded = base64.b32encode(digest).decode().rstrip("=").lower()
    nonce = "mf1:" + encoded[:40]
    if not re.fullmatch(r"mf1:[a-z2-7]{40}", nonce):
        raise ValueError(f"bad nonce {nonce!r}")
    return nonce


def main() -> int:
    key = os.environ["CT_API_KEY"]
    body = {
        "client_order_id": bind_nonce(
            SLUG, os.environ["MAKEFUN_ACCOUNT_ID"],
            os.environ["PREDICTED_AGENT_ID"]),
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    # The nonce is deterministic and the venue dedupes on
    # client_order_id, so retrying after a dropped reply returns the
    # same order and receipt instead of placing a second bind.
    accepted = None
    last_exc: Exception | None = None
    for _ in range(4):
        try:
            req = urllib.request.Request(
                API + "/v1/orders", data=json.dumps(body).encode(),
                method="POST",
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {key}",
                         "User-Agent": "vortex-calm-current/1.0"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                accepted = json.loads(resp.read().decode())
            break
        except Exception as exc:  # dropped reply: safe to retry
            last_exc = exc
    if accepted is None:
        raise RuntimeError(f"bind order failed: {last_exc}")
    payload = {"handle": os.environ["PREDICTED_AGENT_HANDLE"],
               "order": accepted["order"],
               "receipt": accepted["receipt"]}
    out = Path(__file__).resolve().parent / "PREDICTED.json"
    out.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"bound @{payload['handle']} nonce={body['client_order_id']} "
          f"order={accepted['order'].get('id')} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
