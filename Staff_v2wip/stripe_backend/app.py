"""
Concept Staff — Pro licensing backend (Stripe)
============================================================================

A tiny Flask service that turns a Stripe payment into a license key and lets
the desktop app verify keys. Deploy it anywhere that runs Python (Render,
Railway, Fly.io, Replit, a VPS...).

Endpoints
  GET  /success?session_id=...   Stripe redirects here after checkout. Verifies
                                 the session was paid, then shows the buyer the
                                 license key to paste into the app.
  POST /verify   {"key": "..."}  The desktop app calls this to validate a key.
                                 Returns {"valid": true/false, "email": "..."}.
  POST /webhook                  Optional Stripe webhook hardening (fulfils the
                                 key even if the buyer closes the success page).

Environment variables
  STRIPE_SECRET_KEY      sk_live_... or sk_test_...        (required)
  STRIPE_WEBHOOK_SECRET  whsec_...   (only if you wire up /webhook)
  LICENSE_DB             path to the JSON key store (default: licenses.json)
  PORT                   port to listen on (default: 5001)

See README.md for the full Stripe + deploy walkthrough.
"""

import os
import json
import secrets
import threading

import stripe
from flask import Flask, request, jsonify

stripe.api_key = os.environ["STRIPE_SECRET_KEY"]
WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
DB_PATH = os.environ.get("LICENSE_DB", "licenses.json")

_lock = threading.Lock()
app = Flask(__name__)


# ── tiny JSON key store (swap for a real DB when you scale) ─────────────────────
def _load():
    try:
        with open(DB_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save(db):
    tmp = DB_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=2)
    os.replace(tmp, DB_PATH)


def _key_for_session(session_id, email="", subscription_id=""):
    """Get-or-create a license key bound to one paid checkout session, so the
    success page and the webhook can't mint two keys for one purchase. For a
    subscription we also record the subscription id so lifecycle webhooks
    (cancel / failed renewal) can flip the key inactive later."""
    with _lock:
        db = _load()
        for k, rec in db.items():
            if rec.get("session_id") == session_id:
                if subscription_id and not rec.get("subscription_id"):
                    rec["subscription_id"] = subscription_id
                    _save(db)
                return k
        key = "CS-" + "-".join(secrets.token_hex(2).upper() for _ in range(4))
        db[key] = {"session_id": session_id, "email": email,
                   "subscription_id": subscription_id, "active": True}
        _save(db)
        return key


def _set_active_by_subscription(subscription_id, active):
    """Flip every key bound to a subscription active/inactive (cancellations,
    renewals, payment failures)."""
    if not subscription_id:
        return
    with _lock:
        db = _load()
        changed = False
        for rec in db.values():
            if rec.get("subscription_id") == subscription_id and rec.get("active") != active:
                rec["active"] = active
                changed = True
        if changed:
            _save(db)


# ── routes ──────────────────────────────────────────────────────────────────
@app.get("/success")
def success():
    sid = request.args.get("session_id", "")
    if not sid:
        return "Missing session id.", 400
    try:
        sess = stripe.checkout.Session.retrieve(sid)
    except Exception as e:
        return f"Could not verify payment: {e}", 400
    if sess.get("payment_status") != "paid":
        return "Payment not completed.", 402
    email = (sess.get("customer_details") or {}).get("email", "")
    key = _key_for_session(sid, email, sess.get("subscription") or "")
    return f"""<!doctype html><html><head><meta charset="utf-8">
      <title>Concept Staff Pro</title></head>
      <body style="font-family:Georgia,serif;background:#140a26;color:#eee;
        text-align:center;padding:60px 20px">
        <h1 style="color:#ffcf5a">Thank you!</h1>
        <p>Your Concept Staff Pro license key:</p>
        <p style="font-size:26px;font-weight:bold;color:#7fd4ff;
           letter-spacing:2px;margin:24px 0">{key}</p>
        <p>Open Concept Staff &rarr; <b>Unlock Pro</b> &rarr; paste this key
           &rarr; <b>Activate</b>.</p>
        <p style="color:#9a8fc0;font-size:13px">Keep this key safe — it's tied
           to your purchase.</p>
      </body></html>"""


@app.post("/verify")
def verify():
    data = request.get_json(silent=True) or {}
    key = (data.get("key") or "").strip()
    rec = _load().get(key)
    if rec and rec.get("active"):
        return jsonify(valid=True, email=rec.get("email", ""))
    return jsonify(valid=False, message="Key not recognised."), 200


@app.post("/webhook")
def webhook():
    if not WEBHOOK_SECRET:
        return "Webhook not configured.", 400
    try:
        event = stripe.Webhook.construct_event(
            request.data, request.headers.get("Stripe-Signature", ""),
            WEBHOOK_SECRET)
    except Exception as e:
        return str(e), 400
    etype = event["type"]
    obj = event["data"]["object"]
    if etype == "checkout.session.completed":
        email = (obj.get("customer_details") or {}).get("email", "")
        _key_for_session(obj["id"], email, obj.get("subscription") or "")
    elif etype in ("customer.subscription.updated", "customer.subscription.created"):
        # active / trialing keep Pro on; past_due / unpaid / canceled turn it off
        live = obj.get("status") in ("active", "trialing")
        _set_active_by_subscription(obj.get("id", ""), live)
    elif etype == "customer.subscription.deleted":
        _set_active_by_subscription(obj.get("id", ""), False)
    return "", 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5001)))
