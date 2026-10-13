"""Durable ledger for browser worker runs.

Same idempotency rule as the rest of the offline module: one (owner, request_id)
pair maps to one run, and replaying the same request returns the stored receipt
instead of touching the browser again.
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

SAFE_NAME = re.compile(r"[^0-9A-Za-z._-]+")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def safe_evidence_name(name: str) -> str:
    """Directory-safe slug. Dots are dropped entirely so `..` cannot survive."""
    cleaned = SAFE_NAME.sub("_", unicodedata.normalize("NFKD", name)).replace(".", "_")
    return cleaned.strip("_")[:80] or "evidence"


class BrowserRunLedger:
    def __init__(self, settings) -> None:
        self.root = Path(settings.storage_dir).resolve() / "listing-browser"
        self.evidence_root = self.root / "evidence"
        self.database_path = self.root / "runs.sqlite3"
        self.evidence_root.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS listing_browser_runs (
                    id TEXT PRIMARY KEY,
                    owner_id TEXT NOT NULL,
                    request_id TEXT NOT NULL,
                    task_id TEXT,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL,
                    receipt TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(owner_id, request_id)
                );
                CREATE INDEX IF NOT EXISTS ix_listing_browser_runs_owner
                    ON listing_browser_runs(owner_id, created_at DESC);
                """
            )

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database_path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=10000")
        try:
            with db:
                yield db
        finally:
            db.close()

    def evidence_dir(self, owner_id: str, run_id: str) -> Path:
        path = self.evidence_root / safe_evidence_name(owner_id) / safe_evidence_name(run_id)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def claim(self, owner_id: str, payload, receipt: dict) -> tuple[dict, bool, str]:
        """Insert a RUNNING run, or return the stored receipt for a replay."""
        canonical = payload.model_dump_json(exclude_none=True)
        run_id = str(uuid4())
        timestamp = _now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT id, payload, receipt FROM listing_browser_runs WHERE owner_id=? AND request_id=?",
                (owner_id, payload.request_id),
            ).fetchone()
            if existing is not None:
                if existing["payload"] != canonical:
                    raise ValueError("同一请求编号不能提交不同内容")
                return json.loads(existing["receipt"]), False, existing["id"]
            db.execute(
                "INSERT INTO listing_browser_runs"
                " (id, owner_id, request_id, task_id, payload, status, receipt, created_at, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    run_id, owner_id, payload.request_id, payload.task_id, canonical,
                    receipt.get("status", "RUNNING"),
                    json.dumps(receipt, ensure_ascii=False), timestamp, timestamp,
                ),
            )
        return receipt, True, run_id

    def update(self, owner_id: str, run_id: str, receipt: dict) -> dict:
        with self.connect() as db:
            db.execute(
                "UPDATE listing_browser_runs SET status=?, receipt=?, updated_at=?"
                " WHERE id=? AND owner_id=?",
                (receipt.get("status", "RUNNING"), json.dumps(receipt, ensure_ascii=False),
                 _now(), run_id, owner_id),
            )
        return receipt

    def get(self, owner_id: str, run_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT receipt FROM listing_browser_runs WHERE id=? AND owner_id=?",
                (run_id, owner_id),
            ).fetchone()
        return json.loads(row["receipt"]) if row and row["receipt"] else None

    def list_runs(self, owner_id: str, limit: int = 20) -> list[dict]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT receipt FROM listing_browser_runs WHERE owner_id=?"
                " ORDER BY created_at DESC LIMIT ?",
                (owner_id, limit),
            ).fetchall()
        return [json.loads(row["receipt"]) for row in rows if row["receipt"]]

    def runs_for_task(self, owner_id: str, task_id: str, limit: int = 5) -> list[dict]:
        """给离线任务投影用：这个任务被真实浏览器执行过几次、结果如何。"""
        with self.connect() as db:
            rows = db.execute(
                "SELECT receipt FROM listing_browser_runs WHERE owner_id=? AND task_id=?"
                " ORDER BY created_at DESC LIMIT ?",
                (owner_id, task_id, limit),
            ).fetchall()
        return [json.loads(row["receipt"]) for row in rows if row["receipt"]]

    def latest(self, owner_id: str) -> dict | None:
        runs = self.list_runs(owner_id, limit=1)
        return runs[0] if runs else None
