# Easy Go Easy Come — setup and status

Customer support: the website includes direct WhatsApp chat and SMS compose shortcuts for EGEC at +233572354554 (no provider account required for customer-initiated contact). Automatic Hubtel SMS and WhatsApp Cloud API order notifications still require provider credentials and approved sender/templates; test mode is the default. See **INTEGRATIONS_SETUP.md**.

## What runs today
- `server.py`: Python standard library + SQLite. No paid accounts needed.
- `public/`: a hash-routed web app (phones, tablets, desktop). Works offline from the server.
- Payments: **test mode only** (`PAYMENT_MODE=mock`). No money moves.

```
python3 server.py --init-only                 # create the database
python3 server.py --demo                      # add demo products and demo accounts (test data)
ADMIN_EMAIL=... ADMIN_PASSWORD=... python3 server.py
tests/test_flows.py                           # 120 API checks (starts its own server)
tests/browser_test.py                         # browser checks, phone/tablet/desktop (needs Playwright + Chromium)
supabase/tests: npm install && node rls_test.mjs   # 85 row-level-security checks on supabase/schema.sql
```

Demo accounts (change or delete before going live): `customer@demo.egec.local`, `seller@demo.egec.local`, `rider@demo.egec.local`, password `Demo-Pass-123`. Demo products are flagged `is_demo` and are placeholders, not real stock or prices.

## Decisions still needed from you
1. **Database/backend:** the brief asks for Supabase. The running build uses SQLite. `supabase/schema.sql` is the Supabase version. It has been tested on an in-process Postgres with a stub of Supabase's `auth` and `storage` schemas, **not on a real Supabase project**. Migrating means porting the server's order, payment and rider logic to Supabase (Edge Functions or RPC) and wiring the app to Supabase Auth. Confirm before we do that.
2. **Map provider:** Google Maps (chosen). Set `GOOGLE_MAPS_API_KEY` in the server environment and restrict the key by HTTP referrer. Until the key is set, the maps show a notice and address, GPS or coordinate entry still work.
3. **Affiliate programmes:** Jumia's affiliate programme is at affiliates.jumia.com. Amazon Creators API needs an approved Associates account with qualifying sales, which is not yet in place. Kikuu has no public partner API found. Use the manual import route (admin → Affiliate) until an approved feed or API exists. Do not scrape.

## Paystack (test mode)
1. Create a Paystack account and copy the **test** secret key (`sk_test_...`) into `PAYSTACK_SECRET_KEY`.
2. Set `PAYMENT_MODE=paystack` and `PUBLIC_URL` to a public https address (Paystack must reach the webhook).
3. In the Paystack dashboard, set the webhook URL to `PUBLIC_URL/api/webhooks/paystack`.
4. Test MoMo, Telecel Cash, AirtelTigo, cards and refunds with Paystack's test channels.

**Status:** not tested. The sandbox has no Paystack test key and its outbound call to Paystack was refused (HTTP 403). What *is* tested: a webhook with a wrong signature is refused (401), and a valid-looking event that cannot be verified with Paystack returns 502, so nothing is marked paid. Refund handling is not implemented yet.

## Supabase
1. Create a project; copy the URL, anon key and service role key.
2. SQL editor → run `supabase/schema.sql` (idempotent).
3. Auth → enable email sign-up; set the password-reset redirect to your site.
4. Keep the service role key on the server only.

**Status:** schema and RLS tested locally (85 checks). Not yet connected to the app.

## Google Maps Platform or Mapbox
Create a key, restrict it by referrer/URL and by API, and set the variable in `.env`. Mapbox: use a public `pk.` token restricted to your domain. Not wired in yet.

## Privacy, terms and account deletion
- In-app: Terms of Service and Privacy Policy (Help & policies → legal). Account deletion: Account → "Delete my account" (requires password). Deletion anonymises the account and keeps orders and payments for accounting.
- Location: a customer's position is shared only after they tap Start, only with the assigned rider, and it stops on delivery, on Stop, or on leaving the page. The rider shares only during an active delivery. Only the latest rider position is stored; there is no location history.
- **Before launch, have a Ghana-qualified lawyer review the policies.** The policy text is a draft.

## Production checklist
- `EGEC_DEV=0` (stops reset codes being written to logs).
- `COOKIE_SECURE=1` behind HTTPS.
- Remove or change demo accounts; set a strong admin password.
- Keep the Paystack secret and Supabase service key out of the front end.
- Back up the database; review the audit log.
