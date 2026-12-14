# Run Easy Go Easy Come on your laptop (VS Code)

This guide runs the full website on your computer at http://localhost:8000. It needs no internet, no paid accounts and no npm packages. Payments are test payments only, and no money moves.

## What you need
- **Python 3.10 or newer.** Check with `python3 --version` (Windows: `python --version`). Python 3.13 was used to test this build.
- **VS Code** (optional, but recommended). The "Python" extension from Microsoft is useful.
- **Node.js** is optional. It is only needed for the `npm run` shortcuts and for the Supabase test folder.
- **Browser tests only:** `pip install playwright` and then `python -m playwright install chromium`.

## 1. Open the project
1. In VS Code choose **File → Open Folder** and select the `egec-marketplace` folder.
2. Open a terminal with **Terminal → New Terminal** (Ctrl+` on Windows and Linux, Cmd+` on Mac).
3. Check that the terminal is in the project folder. `ls` on Mac/Linux, `dir` on Windows, should show `server.py`.

Windows note: if `python3` is not found, use `python` in place of `python3` in every command below.

## 2. Create the database
The database is a single SQLite file, `data/egec.db`. It is created automatically. Its location can be changed with the `EGEC_DB` setting.

```bash
python3 server.py --init-only            # creates the empty database and its tables
python3 server.py --demo --init-only     # adds demo stores, 57 demo products and demo accounts (test data only)
```

Or with npm: `npm run db:demo`

## 3. Set the settings for this terminal session
The server reads its settings from environment variables. It does **not** load the `.env` file by itself. Set the values in the same terminal you use to start the server. Set the server to listen only on your own computer:

**Mac or Linux (bash or zsh):**
```bash
export HOST=127.0.0.1
export PORT=8000
export EGEC_DEV=1
export ADMIN_EMAIL=admin@example.com
export ADMIN_PASSWORD=ChangeMe12345
```

**Windows (PowerShell):**
```powershell
$env:HOST="127.0.0.1"
$env:PORT="8000"
$env:EGEC_DEV="1"
$env:ADMIN_EMAIL="admin@example.com"
$env:ADMIN_PASSWORD="ChangeMe12345"
```

- `ADMIN_EMAIL` and `ADMIN_PASSWORD` create the admin account the first time the server starts. The password needs at least 8 characters, with letters and numbers.
- `EGEC_DEV=1` prints password-reset codes in the terminal. That is fine on your laptop and must be `0` on any live server.
- Any other names in `.env.example` (Paystack, Google Maps, Supabase) are optional. Leave them out until you have the keys. Without them the site still runs, and the map shows a "not configured" notice.

## 4. Start the development server
```bash
python3 server.py --demo
```
Or with npm: `npm run start`

Then open **http://localhost:8000** in your browser. The sign-in page opens first. Stop the server with **Ctrl+C** in the terminal.

Use the demo accounts (password `Demo-Pass-123`):

| Role     | Email                       |
|----------|-----------------------------|
| Customer | customer@demo.egec.local    |
| Seller   | seller@demo.egec.local      |
| Rider    | rider@demo.egec.local       |
| Admin    | the `ADMIN_EMAIL` you set   |

Demo products have placeholder prices and no real photos.

**Note:** the terminal that runs the server must stay open. Each time you start the server, set the settings from step 3 again.

## 5. Run the tests
```bash
python3 tests/test_flows.py      # API checks: starts its own server with a temporary database
python3 tests/browser_test.py    # browser checks for phone, tablet and desktop (needs Playwright)
python3 tests/offline_test.py    # offline copy checks (needs Playwright, and the offline file built first)
```
Or with npm: `npm run test:api`, `npm run test:browser`, `npm run test:offline`.

To rebuild the single-file offline copy, the server must be running on port 8000:
```bash
python3 offline/build_offline.py
```
This writes `downloads/egec-shop-offline.html`.

## 6. Reset everything
Stop the server, delete the `data` folder, then repeat steps 2 and 4.

## Project layout
| Path | What it is |
|------|------------|
| `server.py` | The server: API, database schema, orders, payments (test mode), rides, admin |
| `public/index.html`, `public/app.css`, `public/app.js` | The website: screens, styles and browser logic |
| `offline/` | Builds the single-file offline copy |
| `downloads/egec-shop-offline.html` | The offline copy (open it in any browser, no server needed) |
| `tests/` | API, browser and offline test scripts |
| `supabase/schema.sql` | The Supabase/Postgres schema (not connected to the app yet) |
| `supabase/tests/` | Row-level security tests for the Supabase schema (needs `npm install`) |
| `SETUP.md` | Status of each integration, and the decisions still open |
| `.env.example` | The full list of settings, with notes |
| `package.json` | Shortcut commands for npm and VS Code |

## Troubleshooting
- **"Address already in use" or port 8000 busy:** set another port, for example `PORT=8001`, and open http://localhost:8001.
- **The page is blank or says "Cannot reach the shop server":** check that the terminal shows the server running, then refresh the page.
- **Sign-in fails with "incorrect":** check the email and password. Demo accounts use `Demo-Pass-123`.
- **"Too many attempts":** the server limits sign-in attempts per computer. Wait a few minutes, or restart the server.
- **Map says "not configured":** this is expected until a Google Maps key is set. Address and GPS entry still work.
- **Start again from scratch:** follow step 6.

## Not finished yet
These parts are not complete, so do not treat them as live features: Supabase connection, live Paystack payments (test keys not verified), Google Maps key, and real photos for the products without a licensed image yet (see the photo section). See `SETUP.md` for the status of each.

## Product photos (admin only)

- Sign in as the admin, open **Admin → Products**, and use **Add a product** or the **Photos** button on any product.
- Every photo needs a **source** (who or where it came from), a **licence** from the list, and the confirmation box. Links are required unless you own the photo.
- Sellers cannot upload photos; the EGEC team adds them so the licence is recorded.
- Do not copy photos from other shops or websites. Use your own photos, licensed stock, manufacturer press images with permission, or CC0 / CC BY / CC BY-SA images with credit.

**Importing licensed photos from Wikimedia Commons** (needs internet; run after `--demo`):

```
python3 tools/product_photos.py candidates "Samsung Galaxy A15"    # list matches with their licence
python3 tools/product_photos.py import tools/photo_manifest.json   # import the photos in the manifest
```

- Only CC0, public domain, CC BY and CC BY-SA files are accepted. NC, ND and unknown licences are refused.
- Each photo keeps its source page, author, licence and a credit line, shown under the photo in the shop.
- A photo marked "representative" shows a related model, not the exact product. The credit line says which model it shows.
- The import skips photos that are already there, so it is safe to run again.

## Rides

- Passengers book from **Rides**. A request that no driver accepts within 15 minutes is cancelled automatically, and the passenger can book again.
- Drivers can cancel an accepted or arrived ride before the trip starts. Once the trip has started it cannot be cancelled.

## Notifications and maps (test mode by default)

- Copy `.env.example` to `.env` and fill only the values you have. Leave the rest blank.
- `EGEC_NOTIFY_MODE=log` (default) sends nothing. Messages and one-time codes are written to the server log.
- Check configuration at `http://localhost:8000/api/health` (booleans only, no keys).
- Full guide: `INTEGRATIONS_SETUP.md`. Tests: `python3 tests/test_integrations.py` (35 checks, fake credentials).

