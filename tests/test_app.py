import csv
import io
import json
import os
import tempfile
import threading
import unittest
from datetime import date
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from unittest.mock import patch
from urllib.parse import urlparse, parse_qs
from pathlib import Path

import app as finance
import integration_providers as providers


class FinanceApplicationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_patch = patch.object(finance, "DATABASE_PATH", Path(self.temp_dir.name) / "test.db")
        self.database_patch.start()
        self.env_patch = patch.dict(os.environ, {"APP_ENV": "test"})
        self.env_patch.start()
        with finance.connect_db():
            pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), finance.FinanceHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.env_patch.stop()
        self.database_patch.stop()
        self.temp_dir.cleanup()

    def call(self, path, method="GET", data=None, cookie=None, csrf=None):
        headers = {}
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data).encode()
        if cookie:
            headers["Cookie"] = cookie
        if csrf:
            headers["X-CSRF-Token"] = csrf
        req = Request(f"{self.base_url}{path}", data=body, headers=headers, method=method)
        try:
            response = urlopen(req)
        except HTTPError as error:
            response = error
        payload = response.read()
        content_type = response.headers.get("Content-Type", "")
        decoded = json.loads(payload) if "application/json" in content_type else payload.decode()
        set_cookie = response.headers.get("Set-Cookie", "")
        return response.status, decoded, set_cookie

    def register(self, email, business="Northstar"):
        status, body, set_cookie = self.call(
            "/api/register",
            "POST",
            {
                "email": email,
                "password": "correct horse battery staple",
                "businessName": business,
                "currency": "USD",
            },
        )
        self.assertEqual(status, 201)
        return set_cookie.split(";", 1)[0], body["csrfToken"]

    def test_budget_actual_variance_forecast_and_tenant_isolation(self):
        owner_cookie, owner_csrf = self.register("owner@example.com")
        status, dimension, _ = self.call(
            "/api/dimensions", "POST", {"kind": "unit", "name": "Operations"}, owner_cookie, owner_csrf
        )
        self.assertEqual(status, 201)

        year = date.today().year
        period = f"{year}-01"
        status, budget, _ = self.call(
            "/api/budgets", "POST", {"name": "Operating plan", "fiscalYear": year}, owner_cookie, owner_csrf
        )
        self.assertEqual(status, 201)
        status, _, _ = self.call(
            "/api/budget-items",
            "POST",
            {
                "budgetId": budget["id"],
                "category": "Travel",
                "period": period,
                "amount": 1000,
                "dimensionKind": "unit",
                "dimensionId": dimension["id"],
            },
            owner_cookie,
            owner_csrf,
        )
        self.assertEqual(status, 201)
        status, _, _ = self.call(
            "/api/budgets/approve", "POST", {"budgetId": budget["id"]}, owner_cookie, owner_csrf
        )
        self.assertEqual(status, 200)
        status, _, _ = self.call(
            "/api/actuals",
            "POST",
            {
                "category": "Travel",
                "period": period,
                "amount": 1250,
                "dimensionKind": "unit",
                "dimensionId": dimension["id"],
            },
            owner_cookie,
            owner_csrf,
        )
        self.assertEqual(status, 201)

        status, variance, _ = self.call(f"/api/variance?start={period}&end={period}", cookie=owner_cookie)
        self.assertEqual(status, 200)
        self.assertEqual((variance["budget"], variance["actual"], variance["variance"]), (1000.0, 1250.0, 250.0))
        self.assertEqual(variance["rows"][0]["dimensionName"], "Operations")

        status, forecast, _ = self.call(
            f"/api/forecast?start={period}&end={period}&contingency=10", cookie=owner_cookie
        )
        self.assertEqual(status, 200)
        self.assertEqual(forecast["rows"][0]["method"], "approved budget baseline")
        self.assertEqual(forecast["rows"][0]["forecast"], 1100.0)

        other_cookie, other_csrf = self.register("other@example.com", "Other business")
        status, budgets, _ = self.call("/api/budgets", cookie=other_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(budgets, [])
        status, error, _ = self.call(
            "/api/budget-items",
            "POST",
            {"budgetId": budget["id"], "category": "Travel", "period": period, "amount": 1},
            other_cookie,
            other_csrf,
        )
        self.assertEqual(status, 404)
        self.assertEqual(error["error"], "Budget not found.")

    def test_invitation_assigns_viewer_role_and_enforces_read_only_access(self):
        owner_cookie, owner_csrf = self.register("owner@example.com")
        status, invitation, _ = self.call(
            "/api/members/invitations",
            "POST",
            {"email": "viewer@example.com", "role": "viewer"},
            owner_cookie,
            owner_csrf,
        )
        self.assertEqual(status, 201)
        token = parse_qs(urlparse(invitation["invitationUrl"]).query)["invite"][0]
        status, accepted, viewer_cookie = self.call(
            "/api/invitations/accept",
            "POST",
            {"token": token, "email": "viewer@example.com", "password": "viewer password 123"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(accepted["role"], "viewer")
        viewer_cookie = viewer_cookie.split(";", 1)[0]
        status, me, _ = self.call("/api/me", cookie=viewer_cookie)
        self.assertEqual(status, 200)
        self.assertEqual(me["role"], "viewer")
        status, error, _ = self.call(
            "/api/budgets",
            "POST",
            {"name": "Unauthorized", "fiscalYear": date.today().year},
            viewer_cookie,
            accepted["csrfToken"],
        )
        self.assertEqual(status, 403)
        self.assertEqual(error["error"], "Your role does not allow changes.")

    def test_logout_requires_csrf_token(self):
        cookie, csrf = self.register("owner@example.com")
        status, error, _ = self.call("/api/logout", "POST", {}, cookie)
        self.assertEqual(status, 403)
        self.assertEqual(error["error"], "Request verification failed. Refresh the page and try again.")
        status, _, _ = self.call("/api/logout", "POST", {}, cookie, csrf)
        self.assertEqual(status, 200)
        status, error, _ = self.call("/api/me", cookie=cookie)
        self.assertEqual(status, 401)

    def test_forecast_uses_history_and_serves_the_workspace(self):
        cookie, csrf = self.register("planner@example.com")
        previous_year = date.today().year - 1
        for month, amount in ((3, 100), (4, 200)):
            self.call(
                "/api/actuals",
                "POST",
                {"category": "Cloud", "period": f"{previous_year}-{month:02d}", "amount": amount},
                cookie,
                csrf,
            )
        current_year = date.today().year
        status, forecast, _ = self.call(
            f"/api/forecast?start={current_year}-01&end={current_year}-01&contingency=0",
            cookie=cookie,
        )
        self.assertEqual(status, 200)
        row = forecast["rows"][0]
        self.assertEqual(row["method"], "historical average")
        self.assertEqual(row["historicalMonths"], 2)
        self.assertEqual((row["forecast"], row["upside"], row["downside"]), (150, 100, 200))

        status, html, _ = self.call("/")
        self.assertEqual(status, 200)
        self.assertIn("Ledgerly", html)
        status, script, _ = self.call("/app.js")
        self.assertEqual(status, 200)
        self.assertIn("initialize();", script)

    def test_csv_actuals_import_and_date_range_validation(self):
        cookie, csrf = self.register("owner@example.com")
        year = date.today().year
        status, result, _ = self.call(
            "/api/import/actuals",
            "POST",
            {"csv": f"category,period,amount,description\nCloud,{year}-03,90,Hosting\nCloud,{year}-04,110,Hosting"},
            cookie,
            csrf,
        )
        self.assertEqual(status, 201)
        self.assertEqual(result["imported"], 2)
        status, report, _ = self.call(
            f"/api/variance?start={year}-03&end={year}-04", cookie=cookie
        )
        self.assertEqual(status, 200)
        self.assertEqual(report["actual"], 200)
        status, error, _ = self.call(
            f"/api/variance?start={year}-05&end={year}-04", cookie=cookie
        )
        self.assertEqual(status, 400)
        self.assertIn("End period", error["error"])

    def test_integration_provider_contract_normalizes_csv_and_prevents_formulas(self):
        provider = providers.get_provider("csv")
        rows = provider.parse_actuals(
            " Category , PERIOD ,Amount,Description\nCloud,2026-03,90,Hosting"
        )
        self.assertEqual(rows[0]["category"], "Cloud")
        self.assertEqual(rows[0]["period"], "2026-03")
        exported = provider.export_budgets([{
                "budget": "=HYPERLINK(\"https://example.invalid\")",
                "status": "draft",
                "category": "+SUM(1,1)",
                "description": "Safe",
                "scope": "business",
                "dimension": "Business-wide",
                "period": "2026-03",
                "amount": 90,
            }])
        exported_rows = list(csv.reader(io.StringIO(exported)))
        self.assertEqual(exported_rows[1][0], "'=HYPERLINK(\"https://example.invalid\")")
        self.assertEqual(exported_rows[1][2], "'+SUM(1,1)")
        with self.assertRaises(ValueError):
            provider.parse_actuals("category,category,period,amount\nCloud,Cloud,2026-03,1")

    def test_health_endpoint_and_security_headers(self):
        status, body, _ = self.call("/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(body, {"status": "ok"})
        response = urlopen(f"{self.base_url}/")
        self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["Cross-Origin-Opener-Policy"], "same-origin")


if __name__ == "__main__":
    unittest.main()
