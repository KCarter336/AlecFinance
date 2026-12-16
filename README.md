# Ledgerly Financial Workspace

Ledgerly is a multi-tenant business budgeting and financial forecasting application. It supports budgets and actuals for the whole business, units, projects, and teams; monthly budgets with quarterly and annual variance rollups; explainable scenario forecasts; and CSV data exchange.

## Run locally

Requires Python 3.10 or later; there are no Python package dependencies.

```sh
python3 app.py
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) and create a workspace. The SQLite database is created at `data/finance.db`. To change settings, use `HOST`, `PORT`, and `DATABASE_PATH`.

Run tests with:

```sh
python3 -m unittest discover -s tests -v
```

## Run with Docker Compose

Requires Docker Engine and the Docker Compose plugin.

```sh
docker compose up --build
```

The app is published only on `127.0.0.1:8000`; its SQLite data persists in the `finance-data` volume. Use `docker compose down` to stop it. To remove the persisted database as well, use `docker compose down --volumes`. `GET /healthz` checks app and database readiness.

## Deploy a persistent Render pilot

The included `render.yaml` configures a paid, single-instance Docker web service with a 1 GB persistent disk for SQLite, HTTPS-only cookies, and a health check. It deliberately avoids Render's ephemeral free service because that can lose SQLite data on restart.

1. Push this branch to a GitHub repository you control.
2. Sign in to Render, choose **New → Blueprint**, and connect the GitHub repository.
3. Review the Blueprint: the web service and persistent disk use a paid plan. Confirm the plan and disk cost in Render before creating resources.
4. Create the Blueprint. When the deployment is healthy, open its `onrender.com` URL and create the first workspace.

The Blueprint uses `autoDeploy: false`, so later Git pushes do not publish automatically. Deploy updates manually after reviewing them. Back up the persistent disk before upgrades or other risky changes.

This deployment is a small, single-instance pilot, not a hardened public financial service. Registration is open to anyone who can reach the URL; don't enter sensitive or regulated data or invite public users until an independent security review, signup controls, login throttling, account recovery/MFA, data-export/retention policies, and operational backups/monitoring are in place. SQLite and the single persistent disk are not suitable for multiple app instances or high availability. Use a reviewed managed database architecture before scaling.

## Workflows

- Create business units, projects, and teams in **Data & integrations**.
- Create annual draft budgets with monthly line items, then approve them to lock the plan.
- Record actuals manually or import a CSV with `category`, `period` (`YYYY-MM`), and `amount`; `description` is optional.
- Review monthly, quarterly, and annual variances; explore historical and assumption-based forecasts with downside exposure indicators.
- Invite admins, planners, and viewers from **People & access**. Invitation links are single-use and expire after seven days.

See [`docs/GETTING_STARTED.md`](docs/GETTING_STARTED.md) for the workflows, security and deployment notes, and API outline.

## Scope and deployment

This is a local evaluation foundation, not a fully hardened financial SaaS. It uses SQLite and Python's development HTTP server, one currency per business, and a CSV provider. Named accounting-system connectors, MFA, login rate limiting, email delivery, production database operations, backups, and monitoring are not included. Do not expose it directly to the public internet or use it for production financial data without security review and deployment hardening.