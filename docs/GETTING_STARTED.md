# Ledgerly Financial Workspace

Ledgerly is a multi-tenant budgeting and financial-forecasting starter application. It runs with Python's standard library and SQLite; no package installation is required.

## Run locally

```sh
python3 app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000), create a business workspace, and start by adding business units, projects, or teams under **Data & integrations**. Create a draft budget, add monthly category line items, then approve it. Record actuals manually or import a CSV to compare actuals with approved plans.

Set `HOST`, `PORT`, and `DATABASE_PATH` to change the bind address, port, and SQLite file. The default database is `data/finance.db`. Set `COOKIE_SECURE=1` when serving the application over HTTPS so the session cookie is marked `Secure`.

To run the containerized local evaluation setup, use `docker compose up --build`. It binds only to `127.0.0.1:8000`, runs as an unprivileged user with a read-only container filesystem, and stores the database in a named persistent volume. `GET /healthz` is a liveness/readiness endpoint that verifies the database is reachable.

For a hosted pilot, the root `render.yaml` defines a paid Render Docker service, persistent disk, `COOKIE_SECURE=1`, and `/healthz` health check. Import it from Render's Blueprint dashboard after pushing the branch to a GitHub repository and connecting your Render account. Confirm the service and persistent-disk costs before creating resources; review the data-safety warnings in the repository README.

Run the test suite with:

```sh
python3 -m unittest discover -s tests -v
```

## Workflows

- **Budgets:** Create annual draft budgets with monthly line items for business-wide, business-unit, project, or team scopes. Approved budgets are locked; create another plan to revise an approved plan.
- **Actuals and variance:** Record actual costs or import CSV rows with `category`, `period` (`YYYY-MM`), and `amount` columns. `description` is optional. Variances can be viewed monthly, quarterly, or annually by category and scope.
- **Forecasts and risk:** The base case uses the prior 12-month category average when actuals exist, otherwise it uses the approved budget baseline. Inflation and contingency are explicit assumptions; upside/downside ranges use observed category volatility, with a conservative fallback when no history exists. Risk scores are a transparent volatility/contingency indicator, not a probability of loss.
- **Data exchange:** Import up to 5,000 actuals per CSV (2 MB maximum) and export budget line items by fiscal year through the `IntegrationProvider` contract. The registry currently includes the CSV provider; implement and register another adapter to add a connector. Named accounting-system connectors are not included.
- **Access:** Workspaces are tenant-scoped. The owner can invite admins, planners, and viewers. Admins can invite planners and viewers. Invitation links are single-use and expire after seven days; copy and deliver the link to the invited person using an approved channel. Owners and admins can update member roles. Viewers have read-only access.

## Security and deployment notes

This repository is an initial product foundation, not a production deployment package. The app includes tenant-scoped queries, scrypt password hashes, expiring opaque sessions, `HttpOnly`/`SameSite` cookies, CSRF checks on authenticated writes, basic role checks, audit entries, and restrictive browser security headers. It intentionally has no external runtime dependencies.

Before deploying for real financial data, use a supported production WSGI/ASGI server behind TLS, set `COOKIE_SECURE=1`, configure durable encrypted backups and monitoring, add login rate limiting and account recovery/MFA, provide secure invitation delivery, establish retention and incident-response policies, and complete an independent security and privacy review. SQLite is intended for local development and small single-instance evaluation; use a production database and reviewed migration process before scaling or operating a multi-instance service. Do not expose the development server directly to the public internet.

The database uses one reporting currency per business. There is no foreign-exchange conversion, payroll/bank connection, or automated email sending. Forecast outputs are planning estimates and should be reviewed by finance staff before being used for commitments.

## API outline

The browser UI uses the same-origin JSON API. Authenticated write requests require the session cookie and the `X-CSRF-Token` returned by registration, sign-in, invitation acceptance, or `/api/me`.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/register`, `POST /api/login`, `POST /api/logout` | Create or manage a session |
| `GET /api/me` | Current tenant, role, and dimensions |
| `GET /api/budgets`, `POST /api/budgets` | List or create budgets |
| `POST /api/budget-items`, `POST /api/budgets/approve` | Add line items or approve a draft |
| `POST /api/actuals`, `POST /api/import/actuals` | Record or import actual costs |
| `GET /api/variance?start=YYYY-MM&end=YYYY-MM` | Compare approved budgets and actuals |
| `GET /api/forecast?start=YYYY-MM&end=YYYY-MM&inflation=0&contingency=10` | Build cost and risk projections |
| `GET /api/export?year=YYYY` | Download a budget CSV |
| `GET /api/members`, `POST /api/members/invitations`, `POST /api/members/role` | Manage workspace access |
