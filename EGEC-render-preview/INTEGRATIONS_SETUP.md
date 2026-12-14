# Easy Go Easy Come: notifications and maps setup

This guide covers three services that the server calls: **Hubtel SMS**, **WhatsApp Cloud API** and **Google Maps**.
All keys live in the **server's** environment (or a `.env` file next to `server.py`). They are never sent to the browser.

**Status right now:** the integration code is written and tested in **test mode**. No credentials have been supplied yet,
so nothing has been sent to Hubtel, WhatsApp or Google. Every value in `.env.example` that says "Not collected yet" is
a placeholder that you need to fill in.

---

## 1. Set up the local file

1. Copy `.env.example` to `.env` in the project folder.
2. Fill in only the values you have. Leave the rest blank.
3. Never commit `.env` to Git or put it in a zip you share. `.gitignore` already lists it.
4. Restart the server after you change `.env`. Values already set in your terminal take priority over `.env`.

Blank values are ignored. A `#` after a value starts a comment.

---

## 2. Test mode (default)

```
EGEC_NOTIFY_MODE=log
```

In test mode the server **does not send anything**. Each message is written to the server log instead:

```
[TEST MODE] SMS to 23324***456: Easy Go Easy Come code: 482913. It expires in 5 minutes...
```

Test mode is safe to run with real-looking data. Phone numbers are masked in the log. The log does contain one-time
codes, so use test mode only on your own computer, never on a public server.

Check the mode and what is configured at any time:

```
http://localhost:8000/api/health
```

It shows booleans only (`notify_mode`, `sms_configured`, `whatsapp_configured`, `maps_configured`). It never shows keys.

---

## 3. Hubtel SMS and customer SMS shortcut

The website also includes an SMS shortcut to `+233572354554`. On a supported phone it opens the phone's messaging app with the number filled in; the customer reviews and sends the message. A website cannot silently send SMS using a visitor's SIM card.

Automatic OTP and order-alert SMS still requires Hubtel credentials and an approved sender ID.

Used for: one-time codes (OTP), order confirmations, payment received, new-order alerts for vendors,
rider job alerts, and delivery updates.

### Get the credentials
1. Create or sign in to your Hubtel account at the developer portal (developers.hubtel.com).
2. Find the **SMS** product and copy your **Client ID** and **Client Secret**. Start with the sandbox or test credentials.
3. Register a **Sender ID** (at most 11 characters) and wait for approval. Ghana networks reject unregistered sender names.

### Put them in `.env`
```
HUBTEL_CLIENT_ID=...
HUBTEL_CLIENT_SECRET=...
HUBTEL_SENDER_ID=EGEC
```

### Test before going live
1. Keep `EGEC_NOTIFY_MODE=log`. Confirm the messages appear in the log.
2. Switch to `EGEC_NOTIFY_MODE=live`, restart, and send a one-time code to **your own number**.
3. Check that the SMS arrives, then place a test order and check the confirmation.
4. Only then use real customers.

How the request is made: `POST https://sms.hubtel.com/v1/messages/send` with a JSON body
(`From`, `To`, `Content`) and HTTP Basic authentication in a header. The client secret is never placed in a URL.
The sender ID is cut to 11 characters. Phone numbers are converted to international form (`233…`).
A `status` other than `0` in the reply is treated as a failure and logged. Confirm the success code in your sandbox
before you go live.

---

## 4. WhatsApp customer contact and Cloud API notifications

The website now has a direct **WhatsApp us** button linked to the EGEC business contact number `+233572354554`. This opens a normal WhatsApp chat and does not require a Meta developer account or API key. Customers can use it to ask questions and discuss orders manually.

Automated order/status notifications through WhatsApp Cloud API are a separate feature and still require Meta credentials and approved templates. WhatsApp only allows **approved message templates** to start a conversation. Free-form text is only allowed inside
an open 24-hour customer window.

### Set up
1. In Meta for Developers, create an app with the **WhatsApp** product.
2. Use the test number Meta gives you first. Add your own number as a test recipient.
3. Create a **system user** and a permanent access token with `whatsapp_business_messaging` permission. Keep this token secret.
4. Create these templates in WhatsApp Manager and wait for approval. The placeholders are numbered in order.

| Template key (env name) | Suggested text (body parameters in this order) |
|---|---|
| `WHATSAPP_TEMPLATE_PAYMENT_RECEIVED` | "We received your payment for order {{1}}. We are on it." |
| `WHATSAPP_TEMPLATE_NEW_ORDER` | "New order {{1}} includes your products. Please start preparing it." |
| `WHATSAPP_TEMPLATE_ORDER_CONFIRMED` | "Order {{1}} is confirmed. Pay GHS {{2}} on delivery." |
| `WHATSAPP_TEMPLATE_RIDER_JOB` | "New delivery, order {{1}}. Open Rider in the app to start." |
| `WHATSAPP_TEMPLATE_RIDER_ASSIGNED` | "A rider has been assigned to order {{1}}." |
| `WHATSAPP_TEMPLATE_DELIVERED` | "Order {{1}} has been delivered. Thank you for shopping with us." |

Each template key is the template **name** you chose in Meta. Leave a key blank to skip that message on WhatsApp.
Template names must be lowercase with underscores.

### Put them in `.env`
```
WHATSAPP_ACCESS_TOKEN=...
WHATSAPP_PHONE_NUMBER_ID=...
WHATSAPP_BUSINESS_ACCOUNT_ID=...
WHATSAPP_TEMPLATE_NEW_ORDER=egec_new_order
...
EGEC_NOTIFY_CHANNELS=sms,whatsapp
```

WhatsApp is off unless `EGEC_NOTIFY_CHANNELS` includes `whatsapp`. SMS keeps working on its own.

---

## 5. Google Maps

The server uses the key for **address lookup** (Geocoding) and **address suggestions** (Places Autocomplete).
Endpoints: `GET /api/maps/geocode?q=` and `GET /api/maps/suggest?q=`. Both need a signed-in user and are rate limited.
If no key is set they return a clear "not configured" message.

### Get the key
1. In Google Cloud Console, create a project and enable billing (Google requires it, even for the free tier).
2. Enable the **Maps JavaScript API** (the map), the **Geocoding API** and the **Places API** (address lookup).
3. Create an API key.
4. **Restrict it.** Under *API restrictions*, allow only the APIs above. Under *Application restrictions*, use the
   server's IP address for server calls. Use HTTP referrers for any browser-side key. Set a daily quota as well.

### Put it in `.env`
```
GOOGLE_MAPS_API_KEY=...
```

Important: the **map in the browser** uses the Google Maps JavaScript API. Google needs that key in the page, so
`/api/meta` passes it to the browser. It is a browser key, not a server secret. Restrict it by HTTP referrer (your site
domain only) and by API (Maps JavaScript API only). The server-side address lookup uses the same key, so for production
create a second key for the server (Geocoding and Places, restricted by server IP) and keep it out of the browser.
Ask for this change if you want it. The map shows "not configured" until the key is set.

---

## 6. Security checklist

- [ ] Secrets are only in `.env` or the server environment. `grep -r "HUBTEL_CLIENT_SECRET" public/` finds nothing.
- [ ] `/api/health` and `/api/meta` show no key values (the tests check this).
- [ ] `EGEC_DEV=0` in production, so reset codes are not written to the log.
- [ ] `COOKIE_SECURE=1` behind HTTPS.
- [ ] Rotate any key that was ever pasted into chat, email or a screenshot.
- [ ] Keep `EGEC_NOTIFY_MODE=log` until SMS, WhatsApp and maps have each been checked with your own number.

---

## 7. Known limits (be aware before launch)

- Direct WhatsApp chat and the SMS compose shortcut work without provider accounts, but they are customer-initiated and do not send automatic order updates.
- Automatic Hubtel SMS and WhatsApp Cloud API notifications remain in log/test mode until valid credentials are supplied. Do not set `EGEC_NOTIFY_MODE=live` without testing the provider credentials first.

- **One-time codes** are stored in server memory. They are lost when the server restarts and do not work across
  several server processes. Moving them to a database table needs your approval, because it changes the database.
- **Order messages** are sent in a background thread after the order is saved. If Hubtel is down, the order still
  succeeds and the failure is written to the log. There is no retry queue yet.
- **Sender ID approval** and **WhatsApp template approval** are outside the app. Messages fail until they are approved.
- The one-time code check is not yet shown in the sign-up screen. It is ready on the server (`/api/otp/request` and `/api/otp/verify`).

---

## 8. Tests

```
python3 tests/test_integrations.py   # 35 checks: phone formats, OTP rules, test-mode sends, no leaked secrets
python3 tests/test_flows.py          # API checks, including orders
```

These tests use fake credentials and test mode. They do not call Hubtel, WhatsApp or Google. Live checks are
the step after you add your own credentials.
