"""
licensing.py  —  Concept Staff Pro licensing  (Stripe-backed, stdlib only)
============================================================================

Free vs Pro model: free abilities always work; the Pro abilities are locked
until the user buys Pro and activates a license key.

Flow
  1. User clicks "Unlock Pro"  ->  open_checkout() opens the Stripe Payment
     Link in their browser.
  2. After paying, Stripe redirects to the backend's /success page, which
     shows the buyer their license key (see stripe_backend/).
  3. User pastes the key into the app  ->  activate(key) validates it against
     the backend /verify endpoint and stores it locally (license.json).
  4. On every launch the app trusts the cached license within an offline grace
     window and re-verifies online in the background, so a copied license file
     alone stops working once the server revokes / refunds the key.

Everything configurable lives in pay_config.json so you can point the app at
your own Stripe Payment Link + backend without editing code.

Zero third-party dependencies: urllib / json / webbrowser only.
"""

import os
import json
import time
import threading
import webbrowser
import urllib.request
import urllib.error

HERE         = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE  = os.path.join(HERE, "pay_config.json")
LICENSE_FILE = os.path.join(HERE, "license.json")

DEFAULT_CONFIG = {
    "payment_link_url": "",          # https://buy.stripe.com/xxxxxxxx
    "verify_url":       "",          # https://your-backend.example.com/verify
    "product_name":     "Concept Staff Pro",
    "price_display":    "$9.99 / month",
    "offline_grace_days": 7,
}


# ── config / storage ──────────────────────────────────────────────────────────
def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def load_license():
    try:
        with open(LICENSE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_license(data):
    try:
        with open(LICENSE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def clear_license():
    try:
        os.remove(LICENSE_FILE)
    except Exception:
        pass


def is_configured():
    cfg = load_config()
    return bool(cfg.get("payment_link_url") and cfg.get("verify_url"))


# ── checkout ──────────────────────────────────────────────────────────────────
def open_checkout():
    """Open the Stripe Payment Link in the browser. False if not configured."""
    url = load_config().get("payment_link_url")
    if url:
        webbrowser.open(url)
        return True
    return False


# ── verification ──────────────────────────────────────────────────────────────
def _verify_online(key):
    """Return (ok, info). info carries 'email' on success or 'error' on fail."""
    url = load_config().get("verify_url")
    if not url:
        return False, {"error": "no_verify_url"}
    try:
        body = json.dumps({"key": key}).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return bool(data.get("valid")), data
    except urllib.error.URLError as e:
        return False, {"error": "network", "detail": str(e)}
    except Exception as e:
        return False, {"error": "bad_response", "detail": str(e)}


def activate(key):
    """User-initiated key activation (blocking). Returns (ok, message)."""
    key = (key or "").strip()
    if not key:
        return False, "Enter a license key first."
    ok, info = _verify_online(key)
    if ok:
        lic = load_license()
        lic.update({"key": key, "verified_at": time.time(),
                    "email": info.get("email", "")})
        lic.pop("demo", None)
        _save_license(lic)
        return True, "Pro unlocked — thank you!"
    err = info.get("error")
    if err == "no_verify_url":
        return False, "Payment isn't configured yet (set verify_url in pay_config.json)."
    if err == "network":
        return False, "Couldn't reach the licensing server. Check your connection."
    return False, info.get("message") or "That key wasn't recognised."


# ── state used by the app ─────────────────────────────────────────────────────
def is_pro_cached():
    """Fast, offline Pro check for startup / redraws (no network)."""
    lic = load_license()
    if lic.get("demo"):
        return True
    if not lic.get("key"):
        return False
    grace = load_config().get("offline_grace_days", 7) * 86400
    return (time.time() - lic.get("verified_at", 0)) < grace


def refresh(callback=None):
    """Background re-verify of the stored key. Revokes the local license on a
    definitive server rejection (refund / revoke). Calls callback(is_pro_bool)
    on completion — marshal it onto the UI thread yourself."""
    def work():
        lic = load_license()
        key = lic.get("key")
        if key:
            ok, info = _verify_online(key)
            if ok:
                lic["verified_at"] = time.time()
                _save_license(lic)
            elif info.get("error") not in ("network", "no_verify_url"):
                clear_license()        # server says this key is dead
        if callback:
            callback(is_pro_cached())
    threading.Thread(target=work, daemon=True).start()


# ── developer preview (remove the dev button before shipping) ──────────────────
def set_demo(val):
    lic = load_license()
    if val:
        lic["demo"] = True
    else:
        lic.pop("demo", None)
    _save_license(lic)
