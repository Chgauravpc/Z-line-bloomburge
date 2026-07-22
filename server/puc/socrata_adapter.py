from __future__ import annotations

import logging
import os
import re

import requests

log = logging.getLogger("zlcg.puc.socrata")

_session = requests.Session()

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class SocrataRateLimitError(Exception):
    pass


class SocrataPUCAdapter:
    def __init__(self, domain: str, dockets_dataset_id: str, field_map: dict | None = None,
                 app_token_env: str | None = None, timeout: int = 20):
        self.domain = domain.rstrip("/")
        self.dockets_dataset_id = dockets_dataset_id
        self.field_map = field_map or {}
        self.app_token_env = app_token_env
        self.timeout = timeout

    def _app_token(self) -> str | None:
        if not self.app_token_env:
            return None
        return os.environ.get(self.app_token_env, "").strip() or None

    def _field(self, name: str) -> str:
        return self.field_map.get(name, name)

    def _get(self, dataset_id: str, params: dict) -> list[dict]:
        url = f"https://{self.domain}/resource/{dataset_id}.json"
        headers = {}
        token = self._app_token()
        if token:
            headers["X-App-Token"] = token
        try:
            resp = _session.get(url, params=params, headers=headers, timeout=self.timeout)
        except Exception as exc:
            log.warning("Socrata request failed for %s (%s)", url, type(exc).__name__)
            return []
        if resp.status_code == 429:
            raise SocrataRateLimitError(url)
        if resp.status_code != 200:
            log.warning("Socrata %s for %s", resp.status_code, url)
            return []
        try:
            body = resp.json()
        except ValueError:
            log.warning("Socrata returned non-JSON for %s", url)
            return []
        return [r for r in body if isinstance(r, dict)] if isinstance(body, list) else []

    def _normalize_docket(self, row: dict) -> dict:
        return {
            "docket_id": row.get(self._field("docket_id")),
            "case_description": row.get(self._field("case_description")),
            "case_type": row.get(self._field("case_type")),
            "date_filed": row.get(self._field("date_filed")),
            "status": row.get(self._field("status")),
            "raw": row,
        }

    def search_dockets(self, query: str | None = None, date_from: str | None = None,
                        date_to: str | None = None, limit: int = 100) -> list[dict]:
        params: dict = {"$limit": limit, "$order": f"{self._field('date_filed')} DESC"}
        if query:
            params["$q"] = query

        clauses = []
        if date_from and _DATE_RE.match(date_from):
            clauses.append(f"{self._field('date_filed')} >= '{date_from}'")
        elif date_from:
            log.warning("PUC search_dockets: ignoring malformed date_from %r", date_from)
        if date_to and _DATE_RE.match(date_to):
            clauses.append(f"{self._field('date_filed')} <= '{date_to}'")
        elif date_to:
            log.warning("PUC search_dockets: ignoring malformed date_to %r", date_to)
        if clauses:
            params["$where"] = " AND ".join(clauses)

        rows = self._get(self.dockets_dataset_id, params)
        return [self._normalize_docket(r) for r in rows]

    def fetch_docket(self, docket_id: str) -> dict:
        rows = self._get(self.dockets_dataset_id,
                          {self._field("docket_id"): docket_id, "$limit": 1})
        if not rows:
            return {}
        return self._normalize_docket(rows[0])
