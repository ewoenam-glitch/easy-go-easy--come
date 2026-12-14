# EGEC — Render preview deployment

This configuration is for a temporary preview only. It does not include demo seed data and keeps payments in mock mode.

## Important limitations

- Render's free web service has an ephemeral filesystem. The SQLite database (`data/egec.db`) and uploaded files can be lost when the service restarts, is redeployed, or sleeps. Do not use this preview for real customer accounts, orders, or payments.
- Payments remain in mock mode; no money moves.
- Before production, move the database to durable managed storage and use persistent storage for uploaded files, then test backups and restore.

## Deploy

1. Put this project in a private GitHub repository (do not commit `.env`, credentials, `data/`, or `uploads/`).
2. In Render, choose **New → Blueprint**, connect that repository, and select its `render.yaml`.
3. When prompted, set `ADMIN_EMAIL` to an email you control and `ADMIN_PASSWORD` to a new, unique password (at least 8 characters, letters and numbers). Never share this password in chat.
4. Create the free service and wait for the deploy to finish.
5. Open the generated `onrender.com` URL and check `/api/health`.

The application creates its database and admin account on first startup. Do not add `--demo` to the start command.
