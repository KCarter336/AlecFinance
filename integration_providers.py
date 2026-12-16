"""Provider contracts and implementations for importing/exporting finance data."""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping, Sequence
from typing import Protocol


class IntegrationProvider(Protocol):
    """Contract implemented by each supported import/export provider."""

    name: str

    def parse_actuals(self, content: str) -> list[dict[str, str]]:
        """Parse raw actuals into normalized rows or raise ValueError."""

    def export_budgets(self, rows: Sequence[Mapping[str, object]]) -> str:
        """Serialize budget rows to a provider-specific interchange format."""


class CSVProvider:
    name = "csv"
    budget_columns = ("budget", "status", "category", "description", "scope", "dimension", "period", "amount")

    def parse_actuals(self, content: str) -> list[dict[str, str]]:
        reader = csv.DictReader(io.StringIO(content))
        if not reader.fieldnames:
            raise ValueError("CSV must include category, period, and amount columns.")
        headers = [header.strip().lower() for header in reader.fieldnames]
        if len(headers) != len(set(headers)):
            raise ValueError("CSV column names must be unique.")
        if not {"category", "period", "amount"}.issubset(headers):
            raise ValueError("CSV must include category, period, and amount columns.")

        normalized = []
        try:
            for line_number, row in enumerate(reader, start=2):
                if None in row:
                    raise ValueError(f"CSV row {line_number} has more values than the header.")
                entry = {
                    (key or "").strip().lower(): (value or "").strip()
                    for key, value in row.items()
                }
                if set(entry) != set(headers):
                    raise ValueError(f"CSV row {line_number} does not match the header.")
                normalized.append(entry)
        except csv.Error as exc:
            raise ValueError("CSV could not be parsed.") from exc
        return normalized

    def export_budgets(self, rows: Sequence[Mapping[str, object]]) -> str:
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=self.budget_columns, extrasaction="ignore")
        writer.writeheader()
        safe_rows = []
        for row in rows:
            safe_rows.append({
                key: self._spreadsheet_safe(value) if key != "amount" else value
                for key, value in row.items()
            })
        writer.writerows(safe_rows)
        return output.getvalue()

    @staticmethod
    def _spreadsheet_safe(value: object) -> object:
        if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "\t", "\r")):
            return "'" + value
        return value


_PROVIDERS: dict[str, IntegrationProvider] = {
    CSVProvider.name: CSVProvider(),
}


def get_provider(name: str) -> IntegrationProvider:
    """Return a configured provider by stable name."""

    try:
        return _PROVIDERS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown integration provider: {name}") from exc


def register_provider(provider: IntegrationProvider) -> None:
    """Register a provider implementation, primarily for application extensions."""

    if not provider.name or provider.name in _PROVIDERS:
        raise ValueError("Provider name is missing or already registered.")
    _PROVIDERS[provider.name] = provider
