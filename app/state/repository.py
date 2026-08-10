import json
import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import RLock

from pydantic import ValidationError

from app.state.models import RunStatus, WorkflowRun, utcnow
from app.state.transitions import validate_transition

logger = logging.getLogger(__name__)


class RepositoryError(RuntimeError):
    """Raised when workflow state cannot be read from or written to storage."""


class RunNotFoundError(KeyError):
    def __init__(self, run_id: str) -> None:
        super().__init__(run_id)
        self.run_id = run_id

    def __str__(self) -> str:
        return f"Run not found: {self.run_id}"


class DuplicateIdempotencyKeyError(RepositoryError):
    def __init__(self, idempotency_key: str) -> None:
        super().__init__(f"Idempotency key already in use: {idempotency_key}")
        self.idempotency_key = idempotency_key


class SQLiteRunRepository:
    def __init__(self, database_url: str) -> None:
        raw_path = database_url.removeprefix("sqlite+aiosqlite:///").removeprefix("sqlite:///")
        self.path = raw_path if raw_path == ":memory:" else str(Path(raw_path).resolve())
        self._lock = RLock()
        self._connection: sqlite3.Connection | None = None
        if self.path == ":memory:":
            self._connection = sqlite3.connect(":memory:", check_same_thread=False)
            self._connection.row_factory = sqlite3.Row
        self._initialize()

    @contextmanager
    def _session(self, operation: str, *, write: bool) -> Iterator[sqlite3.Connection]:
        """Yield a connection, holding the write lock, committing on success and rolling
        back on failure so a partial write is never left behind."""
        self._lock.acquire()
        try:
            db = self._connection
            if db is None:
                try:
                    db = sqlite3.connect(self.path)
                except sqlite3.Error as exc:
                    raise RepositoryError(f"Cannot open workflow database for {operation}") from exc
                db.row_factory = sqlite3.Row
            try:
                yield db
                if write:
                    db.commit()
            except Exception:
                if write:
                    try:
                        db.rollback()
                    except sqlite3.Error:
                        logger.exception("Rollback failed after %s", operation)
                raise
            finally:
                if self._connection is None:
                    db.close()
        finally:
            self._lock.release()

    def _initialize(self) -> None:
        try:
            self._create_schema()
        except sqlite3.Error as exc:
            raise RepositoryError(f"Failed to initialize workflow database at {self.path}") from exc

    def _create_schema(self) -> None:
        with self._session("schema initialization", write=True) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY, idempotency_key TEXT UNIQUE NOT NULL,
                    status TEXT NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS side_effects (
                    action_key TEXT PRIMARY KEY, run_id TEXT NOT NULL, result TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
                    event TEXT NOT NULL, details TEXT NOT NULL, created_at TEXT NOT NULL
                );
            """)

    def healthcheck(self) -> None:
        """Raise RepositoryError if workflow state is not reachable."""
        try:
            with self._session("healthcheck", write=False) as db:
                db.execute("SELECT 1 FROM runs LIMIT 1").fetchone()
        except sqlite3.Error as exc:
            raise RepositoryError("Workflow database is not reachable") from exc

    def save(self, run: WorkflowRun) -> WorkflowRun:
        previous_updated_at = run.updated_at
        run.updated_at = utcnow()
        # Token fields are excluded from public API serialization but must survive persistence.
        persisted = run.model_dump(mode="json")
        persisted["approval_token_hash"] = run.approval_token_hash
        expires_at = run.approval_token_expires_at
        persisted["approval_token_expires_at"] = expires_at.isoformat() if expires_at else None
        payload = json.dumps(persisted)
        try:
            with self._session("run save", write=True) as db:
                db.execute(
                    "INSERT INTO runs VALUES (?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET status=excluded.status, payload=excluded.payload",
                    (run.run_id, run.idempotency_key, run.status.value, payload),
                )
        except sqlite3.IntegrityError as exc:
            run.updated_at = previous_updated_at
            raise DuplicateIdempotencyKeyError(run.idempotency_key) from exc
        except sqlite3.Error as exc:
            run.updated_at = previous_updated_at
            raise RepositoryError(f"Failed to persist run {run.run_id}") from exc
        return run

    def _fetch_run(self, column: str, value: str) -> WorkflowRun | None:
        try:
            with self._session(f"run lookup by {column}", write=False) as db:
                row = db.execute(
                    f"SELECT payload FROM runs WHERE {column} = ?", (value,)
                ).fetchone()
        except sqlite3.Error as exc:
            raise RepositoryError(f"Failed to read run for {column} {value}") from exc
        if row is None:
            return None
        try:
            return WorkflowRun.model_validate_json(row["payload"])
        except ValidationError as exc:
            raise RepositoryError(f"Stored run payload is corrupt: {value}") from exc

    def get(self, run_id: str) -> WorkflowRun:
        run = self._fetch_run("run_id", run_id)
        if run is None:
            raise RunNotFoundError(run_id)
        return run

    def get_by_idempotency_key(self, key: str) -> WorkflowRun | None:
        return self._fetch_run("idempotency_key", key)

    def transition(self, run: WorkflowRun, target: RunStatus, details: dict | None = None) -> None:
        validate_transition(run.status, target)
        previous = run.status
        run.status = target
        try:
            with self._session("state transition", write=True) as db:
                run.updated_at = utcnow()
                persisted = run.model_dump(mode="json")
                persisted["approval_token_hash"] = run.approval_token_hash
                expires_at = run.approval_token_expires_at
                persisted["approval_token_expires_at"] = expires_at.isoformat() if expires_at else None
                db.execute(
                    "INSERT INTO runs VALUES (?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET status=excluded.status, payload=excluded.payload",
                    (run.run_id, run.idempotency_key, run.status.value, json.dumps(persisted)),
                )
                db.execute(
                    "INSERT INTO audit_events(run_id,event,details,created_at) VALUES (?,?,?,?)",
                    (
                        run.run_id,
                        "state_transition",
                        json.dumps({"from": previous, "to": target, **(details or {})}, default=str),
                        utcnow().isoformat(),
                    ),
                )
        except Exception:
            run.status = previous
            raise

    def claim_execution(self, run: WorkflowRun) -> bool:
        if run.status not in {RunStatus.APPROVED, RunStatus.FAILED}:
            return False
        previous = run.status
        run.status = RunStatus.EXECUTING
        try:
            with self._session("execution claim", write=True) as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT status FROM runs WHERE run_id = ?", (run.run_id,)).fetchone()
                if not row or RunStatus(row["status"]) != previous:
                    run.status = previous
                    return False
                run.updated_at = utcnow()
                persisted = run.model_dump(mode="json")
                persisted["approval_token_hash"] = run.approval_token_hash
                expires_at = run.approval_token_expires_at
                persisted["approval_token_expires_at"] = expires_at.isoformat() if expires_at else None
                db.execute(
                    "UPDATE runs SET status = ?, payload = ? WHERE run_id = ? AND status = ?",
                    (run.status.value, json.dumps(persisted), run.run_id, previous.value),
                )
                db.execute(
                    "INSERT INTO audit_events(run_id,event,details,created_at) VALUES (?,?,?,?)",
                    (
                        run.run_id,
                        "state_transition",
                        json.dumps({"from": previous, "to": RunStatus.EXECUTING}, default=str),
                        utcnow().isoformat(),
                    ),
                )
                return True
        except Exception:
            run.status = previous
            raise

    def audit(self, run_id: str, event: str, details: dict) -> None:
        try:
            with self._session("audit write", write=True) as db:
                db.execute(
                    "INSERT INTO audit_events(run_id,event,details,created_at) VALUES (?,?,?,?)",
                    (run_id, event, json.dumps(details, default=str), utcnow().isoformat()),
                )
        except sqlite3.Error as exc:
            raise RepositoryError(f"Failed to record audit event {event} for run {run_id}") from exc

    def effect(
        self, action_key: str, run_id: str, operation: Callable[[], dict]
    ) -> tuple[dict, bool]:
        try:
            with self._session("effect ledger", write=True) as db:
                row = db.execute(
                    "SELECT result FROM side_effects WHERE action_key = ?", (action_key,)
                ).fetchone()
                if row:
                    return self._decode_effect(row["result"], action_key), False
                result = operation()
                db.execute(
                    "INSERT INTO side_effects VALUES (?, ?, ?)",
                    (action_key, run_id, json.dumps(result)),
                )
                return result, True
        except sqlite3.Error as exc:
            raise RepositoryError(f"Failed to record side effect {action_key}") from exc

    async def async_effect(self, action_key: str, run_id: str, operation) -> tuple[dict, bool]:
        with self._session("effect lookup", write=False) as db:
            row = db.execute(
                "SELECT result FROM side_effects WHERE action_key = ?", (action_key,)
            ).fetchone()
            if row:
                return self._decode_effect(row["result"], action_key), False
        result = await operation()
        try:
            with self._session("effect ledger", write=True) as db:
                row = db.execute(
                    "SELECT result FROM side_effects WHERE action_key = ?", (action_key,)
                ).fetchone()
                if row:
                    return self._decode_effect(row["result"], action_key), False
                db.execute(
                    "INSERT INTO side_effects VALUES (?, ?, ?)",
                    (action_key, run_id, json.dumps(result)),
                )
                return result, True
        except sqlite3.Error as exc:
            raise RepositoryError(f"Failed to record side effect {action_key}") from exc

    @staticmethod
    def _decode_effect(result: str, action_key: str) -> dict:
        try:
            return json.loads(result)
        except json.JSONDecodeError as exc:
            raise RepositoryError(f"Stored side-effect result is corrupt: {action_key}") from exc
