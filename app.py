#!/usr/bin/env python3
"""A dependency-free, tenant-scoped budgeting and forecasting application."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import statistics
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from integration_providers import get_provider


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DATABASE_PATH = Path(os.environ.get("DATABASE_PATH", ROOT / "data" / "finance.db"))
SESSION_TTL_SECONDS = 12 * 60 * 60
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "").lower() in {"1", "true", "yes"}
MAX_BODY_SIZE = 2 * 1024 * 1024
ALLOWED_ROLES = {"owner", "admin", "planner", "viewer"}
WRITE_ROLES = {"owner", "admin", "planner"}
ADMIN_ROLES = {"owner", "admin"}
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS tenants (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  currency TEXT NOT NULL CHECK(length(currency) = 3),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memberships (
  tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK(role IN ('owner', 'admin', 'planner', 'viewer')),
  PRIMARY KEY (tenant_id, user_id)
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  csrf_token TEXT NOT NULL,
  tenant_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  expires_at INTEGER NOT NULL,
  FOREIGN KEY (tenant_id, user_id) REFERENCES memberships(tenant_id, user_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS invitations (
  token_hash TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  email TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('admin', 'planner', 'viewer')),
  invited_by TEXT NOT NULL REFERENCES users(id),
  expires_at INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (tenant_id, email)
);
CREATE TABLE IF NOT EXISTS dimensions (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK(kind IN ('unit', 'project', 'team')),
  name TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (tenant_id, kind, name)
);
CREATE TABLE IF NOT EXISTS budgets (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  fiscal_year INTEGER NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft', 'approved')),
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS budget_items (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  budget_id TEXT NOT NULL REFERENCES budgets(id) ON DELETE CASCADE,
  category TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  dimension_kind TEXT NOT NULL DEFAULT 'business' CHECK(dimension_kind IN ('business', 'unit', 'project', 'team')),
  dimension_id TEXT,
  period TEXT NOT NULL,
  amount REAL NOT NULL CHECK(amount >= 0),
  created_at TEXT NOT NULL,
  FOREIGN KEY (dimension_id) REFERENCES dimensions(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS actuals (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  category TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  dimension_kind TEXT NOT NULL DEFAULT 'business' CHECK(dimension_kind IN ('business', 'unit', 'project', 'team')),
  dimension_id TEXT,
  period TEXT NOT NULL,
  amount REAL NOT NULL CHECK(amount >= 0),
  source TEXT NOT NULL DEFAULT 'manual',
  created_at TEXT NOT NULL,
  FOREIGN KEY (dimension_id) REFERENCES dimensions(id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
  id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
  user_id TEXT NOT NULL REFERENCES users(id),
  action TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  occurred_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_budget_tenant_year ON budgets(tenant_id, fiscal_year);
CREATE INDEX IF NOT EXISTS idx_budget_items_tenant_period ON budget_items(tenant_id, period);
CREATE INDEX IF NOT EXISTS idx_actuals_tenant_period ON actuals(tenant_id, period);
CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expires_at);
"""


class APIError(Exception):
    def __init__(self, status: int, message: str):
        self.status = status
        self.message = message
        super().__init__(message)


def connect_db() -> sqlite3.Connection:
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DATABASE_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA journal_mode = WAL")
    db.executescript(SCHEMA)
    return db


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return str(uuid.uuid4())


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, salt_hex, digest_hex = stored.split("$", 2)
        if algorithm != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def validate_period(value: object) -> str:
    if not isinstance(value, str):
        raise APIError(400, "Period must use YYYY-MM format.")
    try:
        parsed = datetime.strptime(value, "%Y-%m")
    except ValueError as exc:
        raise APIError(400, "Period must use YYYY-MM format.") from exc
    if parsed.strftime("%Y-%m") != value:
        raise APIError(400, "Period must use YYYY-MM format.")
    return value


def parse_amount(value: object) -> float:
    if isinstance(value, bool):
        raise APIError(400, "Amount must be a non-negative number.")
    try:
        amount = float(value)
    except (TypeError, ValueError) as exc:
        raise APIError(400, "Amount must be a non-negative number.") from exc
    if not (0 <= amount < 1_000_000_000_000) or amount != amount:
        raise APIError(400, "Amount must be a non-negative number.")
    return round(amount, 2)


def validate_text(value: object, field: str, maximum: int = 120, required: bool = True) -> str:
    if not isinstance(value, str):
        raise APIError(400, f"{field} is required.")
    result = value.strip()
    if (required and not result) or len(result) > maximum:
        raise APIError(400, f"{field} must be between 1 and {maximum} characters.")
    return result


def month_index(period: str) -> int:
    year, month = (int(part) for part in period.split("-"))
    return year * 12 + month - 1


def period_range(start: str, end: str) -> list[str]:
    start = validate_period(start)
    end = validate_period(end)
    if month_index(end) < month_index(start):
        raise APIError(400, "End period must not be before start period.")
    if month_index(end) - month_index(start) > 119:
        raise APIError(400, "Date range cannot exceed 120 months.")
    periods = []
    current = month_index(start)
    while current <= month_index(end):
        year, month0 = divmod(current, 12)
        periods.append(f"{year:04d}-{month0 + 1:02d}")
        current += 1
    return periods


def validate_dimension(
    db: sqlite3.Connection, tenant_id: str, kind: object, dimension_id: object
) -> tuple[str, str | None]:
    if kind is None:
        kind = "business"
    if kind not in {"business", "unit", "project", "team"}:
        raise APIError(400, "Scope must be business, unit, project, or team.")
    if kind == "business":
        if dimension_id:
            raise APIError(400, "Business-wide items cannot reference a dimension.")
        return kind, None
    if not isinstance(dimension_id, str):
        raise APIError(400, "Select a valid unit, project, or team.")
    dimension = db.execute(
        "SELECT id FROM dimensions WHERE tenant_id = ? AND id = ? AND kind = ?",
        (tenant_id, dimension_id, kind),
    ).fetchone()
    if not dimension:
        raise APIError(400, "Select a valid unit, project, or team.")
    return kind, dimension_id


def record_audit(
    db: sqlite3.Connection, tenant_id: str, user_id: str, action: str, entity_type: str, entity_id: str
) -> None:
    db.execute(
        """INSERT INTO audit_log (id, tenant_id, user_id, action, entity_type, entity_id, occurred_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (new_id(), tenant_id, user_id, action, entity_type, entity_id, now_iso()),
    )


def variance_report(db: sqlite3.Connection, tenant_id: str, start: str, end: str) -> dict:
    periods = period_range(start, end)
    placeholders = ",".join("?" for _ in periods)
    rows = db.execute(
        f"""SELECT 'budget' AS source, bi.category, bi.dimension_kind, bi.dimension_id, bi.period, SUM(bi.amount) AS amount
            FROM budget_items bi JOIN budgets b ON b.id = bi.budget_id AND b.tenant_id = bi.tenant_id
            WHERE bi.tenant_id = ? AND bi.period IN ({placeholders}) AND b.status = 'approved'
            GROUP BY bi.category, bi.dimension_kind, bi.dimension_id, bi.period
            UNION ALL
            SELECT 'actual' AS source, a.category, a.dimension_kind, a.dimension_id, a.period, SUM(a.amount) AS amount
            FROM actuals a WHERE a.tenant_id = ? AND a.period IN ({placeholders})
            GROUP BY a.category, a.dimension_kind, a.dimension_id, a.period""",
        (tenant_id, *periods, tenant_id, *periods),
    ).fetchall()
    totals: dict[tuple[str, str, str | None, str], dict[str, float]] = {}
    for row in rows:
        key = (row["category"], row["dimension_kind"], row["dimension_id"], row["period"])
        totals.setdefault(key, {"budget": 0.0, "actual": 0.0})[row["source"]] = row["amount"]
    dimensions = {
        row["id"]: {"name": row["name"], "kind": row["kind"]}
        for row in db.execute("SELECT id, name, kind FROM dimensions WHERE tenant_id = ?", (tenant_id,))
    }
    results = []
    for (category, kind, dimension_id, period), amounts in sorted(totals.items()):
        budget = round(amounts["budget"], 2)
        actual = round(amounts["actual"], 2)
        results.append(
            {
                "category": category,
                "dimensionKind": kind,
                "dimensionId": dimension_id,
                "dimensionName": dimensions.get(dimension_id, {}).get("name", "Business-wide"),
                "period": period,
                "budget": budget,
                "actual": actual,
                "variance": round(actual - budget, 2),
                "variancePercent": round((actual - budget) / budget * 100, 1) if budget else None,
            }
        )
    budget_total = round(sum(item["budget"] for item in results), 2)
    actual_total = round(sum(item["actual"] for item in results), 2)
    return {
        "start": periods[0],
        "end": periods[-1],
        "budget": budget_total,
        "actual": actual_total,
        "variance": round(actual_total - budget_total, 2),
        "variancePercent": round((actual_total - budget_total) / budget_total * 100, 1) if budget_total else None,
        "rows": results,
    }


def forecast_report(
    db: sqlite3.Connection,
    tenant_id: str,
    start: str,
    end: str,
    inflation: float = 0,
    contingency: float = 0,
) -> dict:
    periods = period_range(start, end)
    if not (-50 <= inflation <= 100) or not (0 <= contingency <= 100):
        raise APIError(400, "Inflation must be -50 to 100 percent and contingency 0 to 100 percent.")
    history_start_index = month_index(periods[0]) - 12
    history_start = f"{history_start_index // 12:04d}-{history_start_index % 12 + 1:02d}"
    history_end_index = month_index(periods[0]) - 1
    history_end = f"{history_end_index // 12:04d}-{history_end_index % 12 + 1:02d}"
    actual_rows = db.execute(
        """SELECT category, period, SUM(amount) AS amount FROM actuals
           WHERE tenant_id = ? AND period BETWEEN ? AND ?
           GROUP BY category, period ORDER BY period""",
        (tenant_id, history_start, history_end),
    ).fetchall()
    historical: dict[str, list[float]] = {}
    for row in actual_rows:
        historical.setdefault(row["category"], []).append(float(row["amount"]))

    budget_rows = db.execute(
        """SELECT bi.category, bi.period, SUM(bi.amount) AS amount
           FROM budget_items bi JOIN budgets b ON b.id = bi.budget_id AND b.tenant_id = bi.tenant_id
           WHERE bi.tenant_id = ? AND bi.period BETWEEN ? AND ? AND b.status = 'approved'
           GROUP BY bi.category, bi.period""",
        (tenant_id, periods[0], periods[-1]),
    ).fetchall()
    budget_by_key = {(row["category"], row["period"]): float(row["amount"]) for row in budget_rows}

    categories = sorted(set(historical) | {row["category"] for row in budget_rows})
    rows = []
    totals = {"budget": 0.0, "forecast": 0.0, "upside": 0.0, "downside": 0.0}
    for category in categories:
        samples = historical.get(category, [])
        average = statistics.mean(samples) if samples else 0.0
        deviation = statistics.pstdev(samples) if len(samples) > 1 else 0.0
        volatility = deviation / average if average > 0 else (1.0 if deviation else 0.0)
        risk = min(100, round(volatility * 50 + contingency * 0.5))
        for period in periods:
            budget = budget_by_key.get((category, period), 0.0)
            statistical_base = average
            base = statistical_base if samples else budget
            forecast = base * (1 + inflation / 100) * (1 + contingency / 100)
            swing = min(0.75, max(0.1, volatility))
            upside = forecast * (1 - swing)
            downside = forecast * (1 + swing)
            totals["budget"] += budget
            totals["forecast"] += forecast
            totals["upside"] += upside
            totals["downside"] += downside
            rows.append(
                {
                    "category": category,
                    "period": period,
                    "budget": round(budget, 2),
                    "forecast": round(forecast, 2),
                    "upside": round(upside, 2),
                    "downside": round(downside, 2),
                    "riskScore": risk,
                    "method": "historical average" if samples else "approved budget baseline",
                    "historicalMonths": len(samples),
                }
            )
    return {
        "start": periods[0],
        "end": periods[-1],
        "assumptions": {"inflationPercent": inflation, "contingencyPercent": contingency},
        "budget": round(totals["budget"], 2),
        "forecast": round(totals["forecast"], 2),
        "upside": round(totals["upside"], 2),
        "downside": round(totals["downside"], 2),
        "rows": rows,
    }


class FinanceHandler(BaseHTTPRequestHandler):
    server_version = "FinancePlanner/1.0"
    sys_version = ""

    def log_message(self, fmt: str, *args: object) -> None:
        if os.environ.get("APP_ENV") != "test":
            super().log_message(fmt, *args)

    def _send(self, status: int, payload: object, content_type: str = "application/json; charset=utf-8") -> None:
        if content_type.startswith("application/json"):
            body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
        else:
            body = payload if isinstance(payload, bytes) else str(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if COOKIE_SECURE:
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise APIError(400, "Invalid request body.") from exc
        if length <= 0 or length > MAX_BODY_SIZE:
            raise APIError(413 if length > MAX_BODY_SIZE else 400, "Request body is missing or too large.")
        try:
            value = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise APIError(400, "Request body must be valid JSON.") from exc
        if not isinstance(value, dict):
            raise APIError(400, "Request body must be a JSON object.")
        return value

    def _cookie_token(self) -> str | None:
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except Exception:
            return None
        morsel = cookies.get("session")
        return morsel.value if morsel else None

    def _session(self, require_write: bool = False, require_csrf: bool = False) -> dict:
        token = self._cookie_token()
        if not token:
            raise APIError(401, "Please sign in.")
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with connect_db() as db:
            row = db.execute(
                """SELECT s.csrf_token, s.tenant_id, s.user_id, s.expires_at, u.email, m.role, t.name AS tenant_name, t.currency
                   FROM sessions s JOIN memberships m ON m.tenant_id = s.tenant_id AND m.user_id = s.user_id
                   JOIN users u ON u.id = s.user_id JOIN tenants t ON t.id = s.tenant_id
                   WHERE s.token_hash = ?""",
                (token_hash,),
            ).fetchone()
            if not row or row["expires_at"] < int(time.time()):
                if row:
                    db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
                raise APIError(401, "Your session has expired. Please sign in again.")
            if require_write and row["role"] not in WRITE_ROLES:
                raise APIError(403, "Your role does not allow changes.")
            if (require_write or require_csrf) and not hmac.compare_digest(
                self.headers.get("X-CSRF-Token", ""), row["csrf_token"]
            ):
                raise APIError(403, "Request verification failed. Refresh the page and try again.")
            return dict(row)

    def _set_session_cookie(self, token: str) -> None:
        cookie = f"session={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL_SECONDS}"
        if COOKIE_SECURE:
            cookie += "; Secure"
        self.send_header("Set-Cookie", cookie)

    def _json_response(self, status: int, payload: object, cookie_token: str | None = None) -> None:
        body = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if COOKIE_SECURE:
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        self.send_header("Cache-Control", "no-store")
        if cookie_token:
            self._set_session_cookie(cookie_token)
        self.end_headers()
        self.wfile.write(body)

    def _create_session(self, db: sqlite3.Connection, user_id: str, tenant_id: str) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(24)
        db.execute(
            "INSERT INTO sessions (token_hash, csrf_token, tenant_id, user_id, expires_at) VALUES (?, ?, ?, ?, ?)",
            (hashlib.sha256(token.encode()).hexdigest(), csrf, tenant_id, user_id, int(time.time()) + SESSION_TTL_SECONDS),
        )
        return token, csrf

    def _route(self, method: str, path: str) -> None:
        if method == "GET" and path == "/healthz":
            try:
                with connect_db() as db:
                    db.execute("SELECT 1").fetchone()
            except sqlite3.Error as exc:
                raise APIError(503, "Database is unavailable.") from exc
            return self._send(200, {"status": "ok"})
        if method == "GET" and path == "/":
            try:
                body = (STATIC_DIR / "index.html").read_bytes()
            except OSError as exc:
                raise APIError(500, "Application interface is unavailable.") from exc
            return self._send(200, body, "text/html; charset=utf-8")
        if method == "GET" and path in {"/app.js", "/styles.css"}:
            static_file = STATIC_DIR / path.lstrip("/")
            try:
                body = static_file.read_bytes()
            except OSError as exc:
                raise APIError(404, "File not found.") from exc
            content_type = "text/javascript; charset=utf-8" if path.endswith(".js") else "text/css; charset=utf-8"
            return self._send(200, body, content_type)

        if method == "POST" and path == "/api/register":
            data = self._json_body()
            email = validate_text(data.get("email"), "Email", 254).lower()
            if not EMAIL_PATTERN.match(email):
                raise APIError(400, "Enter a valid email address.")
            password = data.get("password")
            if not isinstance(password, str) or len(password) < 12 or len(password) > 256:
                raise APIError(400, "Password must be between 12 and 256 characters.")
            tenant_name = validate_text(data.get("businessName"), "Business name", 120)
            currency = validate_text(data.get("currency", "USD"), "Currency", 3).upper()
            if not re.fullmatch(r"[A-Z]{3}", currency):
                raise APIError(400, "Currency must be a three-letter ISO code.")
            with connect_db() as db:
                if db.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
                    raise APIError(409, "An account with this email already exists.")
                user_id, tenant_id = new_id(), new_id()
                db.execute(
                    "INSERT INTO users (id, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                    (user_id, email, hash_password(password), now_iso()),
                )
                db.execute(
                    "INSERT INTO tenants (id, name, currency, created_at) VALUES (?, ?, ?, ?)",
                    (tenant_id, tenant_name, currency, now_iso()),
                )
                db.execute(
                    "INSERT INTO memberships (tenant_id, user_id, role) VALUES (?, ?, 'owner')",
                    (tenant_id, user_id),
                )
                token, csrf = self._create_session(db, user_id, tenant_id)
            return self._json_response(201, {"csrfToken": csrf, "email": email, "businessName": tenant_name, "role": "owner"}, token)

        if method == "POST" and path == "/api/login":
            data = self._json_body()
            email = validate_text(data.get("email"), "Email", 254).lower()
            password = data.get("password")
            with connect_db() as db:
                row = db.execute(
                    """SELECT u.id, u.password_hash, m.tenant_id FROM users u
                       JOIN memberships m ON m.user_id = u.id WHERE u.email = ?
                       ORDER BY m.rowid LIMIT 1""",
                    (email,),
                ).fetchone()
                if not row or not isinstance(password, str) or not verify_password(password, row["password_hash"]):
                    raise APIError(401, "Email or password is incorrect.")
                db.execute("DELETE FROM sessions WHERE user_id = ?", (row["id"],))
                token, csrf = self._create_session(db, row["id"], row["tenant_id"])
                details = db.execute(
                    """SELECT u.email, t.name AS businessName, m.role FROM users u
                       JOIN memberships m ON m.user_id = u.id AND m.tenant_id = ?
                       JOIN tenants t ON t.id = m.tenant_id WHERE u.id = ?""",
                    (row["tenant_id"], row["id"]),
                ).fetchone()
            return self._json_response(200, {"csrfToken": csrf, **dict(details)}, token)

        if method == "POST" and path == "/api/logout":
            session = self._session(require_csrf=True)
            token = self._cookie_token()
            with connect_db() as db:
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (hashlib.sha256(token.encode()).hexdigest(),))
            return self._json_response(200, {"ok": True})

        if method == "GET" and path == "/api/me":
            session = self._session()
            with connect_db() as db:
                dimensions = [
                    dict(row)
                    for row in db.execute(
                        "SELECT id, kind, name FROM dimensions WHERE tenant_id = ? ORDER BY kind, name",
                        (session["tenant_id"],),
                    )
                ]
            return self._send(200, {**session, "dimensions": dimensions})

        if method == "GET" and path == "/api/members":
            session = self._session()
            if session["role"] not in ADMIN_ROLES:
                raise APIError(403, "Only an owner or admin can manage workspace access.")
            with connect_db() as db:
                members = [
                    dict(row)
                    for row in db.execute(
                        """SELECT u.email, m.role, u.created_at AS joinedAt
                           FROM memberships m JOIN users u ON u.id = m.user_id
                           WHERE m.tenant_id = ? ORDER BY CASE m.role WHEN 'owner' THEN 0 WHEN 'admin' THEN 1 ELSE 2 END, u.email""",
                        (session["tenant_id"],),
                    )
                ]
                invitations = [
                    {"email": row["email"], "role": row["role"], "expiresAt": row["expires_at"]}
                    for row in db.execute(
                        "SELECT email, role, expires_at FROM invitations WHERE tenant_id = ? AND expires_at > ? ORDER BY created_at DESC",
                        (session["tenant_id"], int(time.time())),
                    )
                ]
            return self._send(200, {"members": members, "invitations": invitations})

        if method == "POST" and path == "/api/members/invitations":
            session = self._session(require_write=True)
            data = self._json_body()
            email = validate_text(data.get("email"), "Email", 254).lower()
            role = data.get("role")
            if not EMAIL_PATTERN.match(email):
                raise APIError(400, "Enter a valid email address.")
            if role not in {"admin", "planner", "viewer"}:
                raise APIError(400, "Choose the admin, planner, or viewer role.")
            if role == "admin" and session["role"] != "owner":
                raise APIError(403, "Only an owner can invite another admin.")
            invite_token = secrets.token_urlsafe(32)
            expires_at = int(time.time()) + 7 * 24 * 60 * 60
            with connect_db() as db:
                if db.execute(
                    "SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.tenant_id = ? AND u.email = ?",
                    (session["tenant_id"], email),
                ).fetchone():
                    raise APIError(409, "That person already belongs to this workspace.")
                db.execute(
                    """INSERT INTO invitations (token_hash, tenant_id, email, role, invited_by, expires_at, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(tenant_id, email) DO UPDATE SET token_hash = excluded.token_hash,
                         role = excluded.role, invited_by = excluded.invited_by,
                         expires_at = excluded.expires_at, created_at = excluded.created_at""",
                    (hashlib.sha256(invite_token.encode()).hexdigest(), session["tenant_id"], email, role,
                     session["user_id"], expires_at, now_iso()),
                )
                record_audit(db, session["tenant_id"], session["user_id"], "invited", "member", email)
            return self._send(201, {
                "email": email,
                "role": role,
                "invitationUrl": f"/?invite={invite_token}",
                "expiresAt": expires_at,
            })

        if method == "POST" and path == "/api/invitations/accept":
            data = self._json_body()
            token = validate_text(data.get("token"), "Invitation token", 128)
            email = validate_text(data.get("email"), "Email", 254).lower()
            password = data.get("password")
            if not EMAIL_PATTERN.match(email):
                raise APIError(400, "Enter a valid email address.")
            if not isinstance(password, str) or len(password) < 12 or len(password) > 256:
                raise APIError(400, "Password must be between 12 and 256 characters.")
            with connect_db() as db:
                invite = db.execute(
                    "SELECT * FROM invitations WHERE token_hash = ? AND email = ? AND expires_at > ?",
                    (hashlib.sha256(token.encode()).hexdigest(), email, int(time.time())),
                ).fetchone()
                if not invite:
                    raise APIError(400, "This invitation is invalid or has expired.")
                user = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
                if user:
                    user_id = user["id"]
                else:
                    user_id = new_id()
                    db.execute(
                        "INSERT INTO users (id, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                        (user_id, email, hash_password(password), now_iso()),
                    )
                db.execute(
                    "INSERT INTO memberships (tenant_id, user_id, role) VALUES (?, ?, ?)",
                    (invite["tenant_id"], user_id, invite["role"]),
                )
                db.execute("DELETE FROM invitations WHERE token_hash = ?", (invite["token_hash"],))
                token_value, csrf = self._create_session(db, user_id, invite["tenant_id"])
                tenant = db.execute(
                    "SELECT t.name AS businessName, m.role FROM tenants t JOIN memberships m ON m.tenant_id = t.id WHERE t.id = ? AND m.user_id = ?",
                    (invite["tenant_id"], user_id),
                ).fetchone()
            return self._json_response(201, {"csrfToken": csrf, "email": email, **dict(tenant)}, token_value)

        if method == "POST" and path == "/api/members/role":
            session = self._session(require_write=True)
            data = self._json_body()
            email = validate_text(data.get("email"), "Email", 254).lower()
            role = data.get("role")
            if role not in ALLOWED_ROLES:
                raise APIError(400, "Choose a valid workspace role.")
            with connect_db() as db:
                target = db.execute(
                    """SELECT m.user_id, m.role FROM memberships m JOIN users u ON u.id = m.user_id
                       WHERE m.tenant_id = ? AND u.email = ?""",
                    (session["tenant_id"], email),
                ).fetchone()
                if not target:
                    raise APIError(404, "Workspace member not found.")
                if target["role"] == "owner" or role == "owner":
                    raise APIError(403, "Workspace ownership cannot be changed here.")
                if session["role"] != "owner" and (target["role"] == "admin" or role == "admin"):
                    raise APIError(403, "Only an owner can change admin access.")
                db.execute(
                    "UPDATE memberships SET role = ? WHERE tenant_id = ? AND user_id = ?",
                    (role, session["tenant_id"], target["user_id"]),
                )
                record_audit(db, session["tenant_id"], session["user_id"], "role_changed", "member", target["user_id"])
            return self._send(200, {"email": email, "role": role})

        if method == "POST" and path == "/api/dimensions":
            session = self._session(require_write=True)
            data = self._json_body()
            kind = data.get("kind")
            if kind not in {"unit", "project", "team"}:
                raise APIError(400, "Dimension kind must be unit, project, or team.")
            name = validate_text(data.get("name"), "Name")
            dimension_id = new_id()
            with connect_db() as db:
                try:
                    db.execute(
                        "INSERT INTO dimensions (id, tenant_id, kind, name, created_at) VALUES (?, ?, ?, ?, ?)",
                        (dimension_id, session["tenant_id"], kind, name, now_iso()),
                    )
                except sqlite3.IntegrityError as exc:
                    raise APIError(409, "That dimension already exists.") from exc
                record_audit(db, session["tenant_id"], session["user_id"], "created", "dimension", dimension_id)
            return self._send(201, {"id": dimension_id, "kind": kind, "name": name})

        if method == "GET" and path == "/api/budgets":
            session = self._session()
            with connect_db() as db:
                rows = [
                    dict(row)
                    for row in db.execute(
                        """SELECT b.id, b.name, b.fiscal_year AS fiscalYear, b.status, COUNT(bi.id) AS itemCount,
                                  COALESCE(SUM(bi.amount), 0) AS total
                           FROM budgets b LEFT JOIN budget_items bi ON bi.budget_id = b.id AND bi.tenant_id = b.tenant_id
                           WHERE b.tenant_id = ? GROUP BY b.id ORDER BY b.fiscal_year DESC, b.created_at DESC""",
                        (session["tenant_id"],),
                    )
                ]
            return self._send(200, rows)

        if method == "POST" and path == "/api/budgets":
            session = self._session(require_write=True)
            data = self._json_body()
            name = validate_text(data.get("name"), "Budget name")
            try:
                year = int(data.get("fiscalYear"))
            except (TypeError, ValueError) as exc:
                raise APIError(400, "Fiscal year must be between 2000 and 2200.") from exc
            if year < 2000 or year > 2200:
                raise APIError(400, "Fiscal year must be between 2000 and 2200.")
            budget_id = new_id()
            with connect_db() as db:
                db.execute(
                    "INSERT INTO budgets (id, tenant_id, name, fiscal_year, created_at) VALUES (?, ?, ?, ?, ?)",
                    (budget_id, session["tenant_id"], name, year, now_iso()),
                )
                record_audit(db, session["tenant_id"], session["user_id"], "created", "budget", budget_id)
            return self._send(201, {"id": budget_id, "name": name, "fiscalYear": year, "status": "draft", "total": 0, "itemCount": 0})

        if method == "POST" and path == "/api/budget-items":
            session = self._session(require_write=True)
            data = self._json_body()
            budget_id = validate_text(data.get("budgetId"), "Budget", 50)
            category = validate_text(data.get("category"), "Category")
            description = validate_text(data.get("description", ""), "Description", 500, required=False)
            period = validate_period(data.get("period"))
            amount = parse_amount(data.get("amount"))
            with connect_db() as db:
                budget = db.execute(
                    "SELECT fiscal_year, status FROM budgets WHERE id = ? AND tenant_id = ?",
                    (budget_id, session["tenant_id"]),
                ).fetchone()
                if not budget:
                    raise APIError(404, "Budget not found.")
                if budget["status"] == "approved":
                    raise APIError(409, "Approved budgets are locked. Create a new budget to revise the plan.")
                if int(period[:4]) != budget["fiscal_year"]:
                    raise APIError(400, "Line item period must be within the budget fiscal year.")
                kind, dimension_id = validate_dimension(db, session["tenant_id"], data.get("dimensionKind"), data.get("dimensionId"))
                item_id = new_id()
                db.execute(
                    """INSERT INTO budget_items
                       (id, tenant_id, budget_id, category, description, dimension_kind, dimension_id, period, amount, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (item_id, session["tenant_id"], budget_id, category, description, kind, dimension_id, period, amount, now_iso()),
                )
                record_audit(db, session["tenant_id"], session["user_id"], "created", "budget_item", item_id)
            return self._send(201, {"id": item_id, "budgetId": budget_id, "category": category, "period": period, "amount": amount})

        if method == "POST" and path == "/api/budgets/approve":
            session = self._session(require_write=True)
            if session["role"] not in ADMIN_ROLES:
                raise APIError(403, "Only an owner or admin can approve budgets.")
            data = self._json_body()
            budget_id = validate_text(data.get("budgetId"), "Budget", 50)
            with connect_db() as db:
                result = db.execute(
                    "UPDATE budgets SET status = 'approved' WHERE id = ? AND tenant_id = ? AND status = 'draft'",
                    (budget_id, session["tenant_id"]),
                )
                if result.rowcount != 1:
                    raise APIError(404, "Draft budget not found.")
                record_audit(db, session["tenant_id"], session["user_id"], "approved", "budget", budget_id)
            return self._send(200, {"id": budget_id, "status": "approved"})

        if method == "GET" and path == "/api/variance":
            session = self._session()
            query = urlparse(self.path).query
            params = dict(part.split("=", 1) for part in query.split("&") if "=" in part)
            today = date.today()
            start = params.get("start", f"{today.year:04d}-01")
            end = params.get("end", f"{today.year:04d}-{today.month:02d}")
            with connect_db() as db:
                result = variance_report(db, session["tenant_id"], start, end)
            return self._send(200, result)

        if method == "POST" and path == "/api/actuals":
            session = self._session(require_write=True)
            data = self._json_body()
            category = validate_text(data.get("category"), "Category")
            description = validate_text(data.get("description", ""), "Description", 500, required=False)
            period = validate_period(data.get("period"))
            amount = parse_amount(data.get("amount"))
            with connect_db() as db:
                kind, dimension_id = validate_dimension(db, session["tenant_id"], data.get("dimensionKind"), data.get("dimensionId"))
                actual_id = new_id()
                db.execute(
                    """INSERT INTO actuals
                       (id, tenant_id, category, description, dimension_kind, dimension_id, period, amount, source, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'manual', ?)""",
                    (actual_id, session["tenant_id"], category, description, kind, dimension_id, period, amount, now_iso()),
                )
                record_audit(db, session["tenant_id"], session["user_id"], "created", "actual", actual_id)
            return self._send(201, {"id": actual_id, "category": category, "period": period, "amount": amount})

        if method == "GET" and path == "/api/forecast":
            session = self._session()
            query = urlparse(self.path).query
            params = dict(part.split("=", 1) for part in query.split("&") if "=" in part)
            today = date.today()
            start = params.get("start", f"{today.year:04d}-{today.month:02d}")
            try:
                end = params.get("end", f"{int(start[:4]) + 1:04d}-{start[5:7]}")
                inflation = float(params.get("inflation", "0"))
                contingency = float(params.get("contingency", "10"))
            except (ValueError, IndexError) as exc:
                raise APIError(400, "Forecast period and assumptions are invalid.") from exc
            with connect_db() as db:
                result = forecast_report(db, session["tenant_id"], start, end, inflation, contingency)
            return self._send(200, result)

        if method == "GET" and path == "/api/export":
            session = self._session()
            query = urlparse(self.path).query
            params = dict(part.split("=", 1) for part in query.split("&") if "=" in part)
            year = params.get("year", str(date.today().year))
            if not year.isdigit() or not (2000 <= int(year) <= 2200):
                raise APIError(400, "Year must be between 2000 and 2200.")
            with connect_db() as db:
                rows = db.execute(
                    """SELECT b.name AS budget, b.status, bi.category, bi.description, bi.dimension_kind,
                              COALESCE(d.name, 'Business-wide') AS dimension, bi.period, bi.amount
                       FROM budget_items bi JOIN budgets b ON b.id = bi.budget_id AND b.tenant_id = bi.tenant_id
                       LEFT JOIN dimensions d ON d.id = bi.dimension_id AND d.tenant_id = bi.tenant_id
                       WHERE bi.tenant_id = ? AND b.fiscal_year = ? ORDER BY bi.period, bi.category""",
                    (session["tenant_id"], int(year)),
                ).fetchall()
            try:
                provider = get_provider("csv")
                output = provider.export_budgets([dict(row) for row in rows])
            except ValueError as exc:
                raise APIError(500, "CSV export provider is unavailable.") from exc
            body = output.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="budget-{year}.csv"')
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return

        if method == "POST" and path == "/api/import/actuals":
            session = self._session(require_write=True)
            data = self._json_body()
            content = data.get("csv")
            if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_BODY_SIZE:
                raise APIError(400, "CSV data is required and must be under 2 MB.")
            entries = []
            try:
                provider = get_provider("csv")
                rows = provider.parse_actuals(content)
                for row in rows:
                    if len(entries) >= 5000:
                        raise APIError(400, "Each import is limited to 5,000 rows.")
                    period = validate_period(row.get("period", ""))
                    category = validate_text(row.get("category"), "Category")
                    amount = parse_amount(row.get("amount"))
                    description = validate_text(row.get("description", ""), "Description", 500, required=False)
                    entries.append((category, description, period, amount))
            except ValueError as exc:
                raise APIError(400, str(exc)) from exc
            if not entries:
                raise APIError(400, "CSV does not contain any data rows.")
            with connect_db() as db:
                for category, description, period, amount in entries:
                    actual_id = new_id()
                    db.execute(
                        """INSERT INTO actuals
                           (id, tenant_id, category, description, dimension_kind, period, amount, source, created_at)
                           VALUES (?, ?, ?, ?, 'business', ?, ?, 'csv', ?)""",
                        (actual_id, session["tenant_id"], category, description, period, amount, now_iso()),
                    )
                    record_audit(db, session["tenant_id"], session["user_id"], "imported", "actual", actual_id)
            return self._send(201, {"imported": len(entries)})

        raise APIError(404, "Endpoint not found.")

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def _handle(self, method: str) -> None:
        path = urlparse(self.path).path
        try:
            self._route(method, path)
        except APIError as exc:
            self._send(exc.status, {"error": exc.message})
        except sqlite3.IntegrityError:
            self._send(400, {"error": "The change conflicts with existing data."})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            self.log_error("Unhandled request error for %s %s", method, path)
            self._send(500, {"error": "An unexpected error occurred."})


def main() -> None:
    with connect_db():
        pass
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), FinanceHandler)
    print(f"Finance Planner listening on http://{host}:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
