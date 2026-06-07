# Concept Staff Pro — licensing backend (Stripe)

This little service connects a Stripe payment to a license key the desktop app
can verify. You host it once; the app talks to it over HTTPS.

## How the pieces fit

```
Staff app  --click "Buy Pro"-->  Stripe Payment Link  (hosted checkout)
buyer pays  -->  Stripe redirects to  /success?session_id=...
/success    -->  verifies payment, shows the buyer a license key  (CS-XXXX-...)
buyer pastes key into the app  -->  app POSTs /verify  -->  Pro unlocked
```

## 1. Stripe setup (no code)

Concept Staff Pro is a **$9.99 / month subscription**.

1. Create a Stripe account → switch to **Test mode** while developing.
2. **Products** → add *Concept Staff Pro* with a **recurring** price:
   $9.99 / month. (Optional founder's discount: make a **Coupon / promotion
   code** like `FOUNDER` for the first cohort instead of changing the price.)
3. **Payment Links** → create a link for that recurring price. Turn on
   **"Allow promotion codes"** if you made a founder coupon.
4. In the Payment Link's **After payment** settings choose **Don't show
   confirmation page → Redirect to your website**, and set the URL to:
   ```
   https://YOUR-BACKEND/success
   ```
   Stripe automatically appends `?session_id={CHECKOUT_SESSION_ID}`.
5. Copy the Payment Link URL (looks like `https://buy.stripe.com/...`).

## 2. Deploy this backend

Any Python host works. Locally:

```bash
cd stripe_backend
pip install -r requirements.txt
export STRIPE_SECRET_KEY=sk_test_...        # Windows PS: $env:STRIPE_SECRET_KEY="sk_test_..."
python app.py                                # serves on :5001
```

For a real deploy (Render/Railway/Fly/VPS) set the same `STRIPE_SECRET_KEY`
env var and expose the service over HTTPS. The license store is `licenses.json`
on disk — put it on a persistent volume, or swap `_load/_save` for a database.

**Webhook (required for subscriptions).** A subscription can end *after*
purchase (cancel, failed renewal), so the server must hear about it to revoke
the key. In Stripe **Developers → Webhooks**, add an endpoint
`https://YOUR-BACKEND/webhook` subscribed to:

  - `checkout.session.completed`      (fulfils the key, even if the buyer
                                       closes the success page)
  - `customer.subscription.updated`   (active/trialing → on; past_due/unpaid → off)
  - `customer.subscription.deleted`   (cancellation → off)

Copy its **signing secret** into `STRIPE_WEBHOOK_SECRET`. The app re-verifies
each key online periodically (with a `offline_grace_days` window for genuine
network outages), so a cancelled subscriber loses Pro within a day or so.

## 3. Point the app at it

Edit `../pay_config.json`:

```json
{
  "payment_link_url": "https://buy.stripe.com/your_link",
  "verify_url": "https://YOUR-BACKEND/verify",
  "product_name": "Concept Staff Pro",
  "price_display": "$9.99 / month",
  "offline_grace_days": 7
}
```

That's it — the app's **Unlock Pro** button now opens your real checkout, and
**Activate** verifies real keys.

## Test it end to end

Use Stripe's test card `4242 4242 4242 4242`, any future expiry, any CVC. Pay,
copy the key off the success page, paste it into the app → Pro unlocks.

## Honest note on enforcement

This is a client-trust model: the app stores a verified key and re-checks it
online (with an offline grace window). A determined user can still patch a
desktop binary. The strongest protection is to route the *valuable* Pro
features (e.g. AI calls) through this same server keyed by license, so a
cracked client gets a dead button rather than free compute. Cosmetic gating
(which is what we have now) is fine for converting honest buyers.
