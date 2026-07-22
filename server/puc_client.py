from __future__ import annotations

import logging
from typing import Protocol

from server import config, puc_store

log = logging.getLogger("zlcg.puc")


class PUCAdapter(Protocol):
    def search_dockets(self, query: str | None = None, date_from: str | None = None,
                        date_to: str | None = None, limit: int = 100) -> list[dict]:
        ...

    def fetch_docket(self, docket_id: str) -> dict:
        ...


_ADAPTERS: dict[str, PUCAdapter] = {}


def register_adapter(state: str, adapter: PUCAdapter) -> None:
    _ADAPTERS[state.upper()] = adapter


def unregister_all() -> None:
    _ADAPTERS.clear()


def get_adapter(state: str) -> PUCAdapter | None:
    return _ADAPTERS.get(state.upper())


def available_states() -> list[str]:
    return sorted(_ADAPTERS.keys())


def available() -> bool:
    return bool(config.PUC_ENABLED and _ADAPTERS)


def search_dockets(state: str, query: str | None = None, date_from: str | None = None,
                    date_to: str | None = None, limit: int = 100) -> list[dict]:
    adapter = get_adapter(state)
    if adapter is None:
        log.warning("PUC adapter not registered for state %s", state)
        return []
    try:
        return adapter.search_dockets(query=query, date_from=date_from, date_to=date_to, limit=limit)
    except Exception:
        log.exception("PUC search_dockets failed for state %s", state)
        return []


def fetch_docket(state: str, docket_id: str) -> dict:
    adapter = get_adapter(state)
    if adapter is None:
        log.warning("PUC adapter not registered for state %s", state)
        return {}
    try:
        return adapter.fetch_docket(docket_id)
    except Exception:
        log.exception("PUC fetch_docket failed for %s/%s", state, docket_id)
        return {}


def sync_state(state: str, db_path=None) -> dict:
    status = {"state": state.upper(), "status": "ok", "rows": 0}

    if get_adapter(state) is None:
        status.update(status="skipped", error="no adapter registered")
        return status

    dockets = search_dockets(state, limit=config.PUC_SYNC_LIMIT)
    if not dockets:
        puc_store.record_sync(state.upper(), "no dockets returned", db_path)
        status.update(status="empty")
        return status

    puc_store.store_raw_dockets(state.upper(), dockets, db_path)
    puc_store.project_dockets(state.upper(), dockets, db_path)
    puc_store.record_sync(state.upper(), None, db_path)
    status.update(rows=len(dockets))
    log.info("PUC %s: %d dockets", state.upper(), len(dockets))
    return status


def sync_all(db_path=None) -> list[dict]:
    results = []
    for state in available_states():
        try:
            results.append(sync_state(state, db_path))
        except Exception:
            log.exception("PUC sync failed for %s", state)
    return results


def init_adapters_from_config() -> None:
    from server.puc.socrata_adapter import SocrataPUCAdapter

    for state, cfg in config.PUC_STATE_SOCRATA_CONFIGS.items():
        if not cfg.get("enabled", True):
            continue
        register_adapter(state, SocrataPUCAdapter(
            domain=cfg["domain"],
            dockets_dataset_id=cfg["dockets_dataset_id"],
            field_map=cfg.get("field_map", {}),
            app_token_env=cfg.get("app_token_env"),
        ))
