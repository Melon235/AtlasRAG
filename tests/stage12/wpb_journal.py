"""Acceptance-only durable one-shot claim store and crash-safe execution journal."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import threading
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from atlasrag.domain.errors import ConfigurationError

StoreMode = Literal["mock", "live"]

REPO_ROOT = Path(__file__).resolve().parents[2]
_SECRET_SUBSTR_RE = re.compile(r"(?:sk-[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9_.-]{8,})")


class JournalPersistenceError(ConfigurationError):
    """Fail-closed error when durable journal or claim state cannot be persisted."""

    def __init__(self, safe_message: str) -> None:
        super().__init__()
        self.safe_message = safe_message
        self.args = (self.code, safe_message)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _fsync_dir(directory: Path) -> None:
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    try:
        dir_fd = os.open(directory, flags)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError:
        pass
    finally:
        os.close(dir_fd)


def _ensure_secure_dir(path: Path, *, mode: int = 0o700) -> Path:
    if path.is_symlink():
        raise JournalPersistenceError(f"Refusing symlink directory: {path}")
    path.mkdir(mode=mode, parents=True, exist_ok=True)
    if path.is_symlink():
        raise JournalPersistenceError(f"Refusing symlink directory: {path}")
    os.chmod(path, mode)
    return path


def _assert_not_inside_repo(path: Path) -> None:
    resolved = path.resolve()
    repo_resolved = REPO_ROOT.resolve()
    if resolved == repo_resolved or repo_resolved in resolved.parents:
        raise JournalPersistenceError(
            f"Durable WP-B1 claim/journal store must live outside repository root: {resolved}"
        )


def _xdg_state_base(environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    raw = str(env.get("XDG_STATE_HOME", "") or "").strip()
    if raw:
        return Path(raw).expanduser()
    home_raw = str(env.get("HOME", "") or "").strip()
    home_path = Path(home_raw).expanduser() if home_raw else Path.home()
    return home_path / ".local" / "state"


def default_live_claim_dir(environ: Mapping[str, str] | None = None) -> Path:
    """Return persistent user-scoped live claim directory independent of pytest/tmp."""
    claim_dir = _xdg_state_base(environ) / "atlasrag" / "stage12_wpb1" / "live_claims"
    _assert_not_inside_repo(claim_dir)
    return claim_dir


def default_live_runs_dir(environ: Mapping[str, str] | None = None) -> Path:
    """Return persistent user-scoped live journal/report root outside /tmp."""
    runs_dir = _xdg_state_base(environ) / "atlasrag" / "stage12_wpb1" / "live_runs"
    _assert_not_inside_repo(runs_dir)
    return runs_dir


def _write_atomic_json(path: Path, data: Mapping[str, Any]) -> None:
    _ensure_secure_dir(path.parent, mode=0o700)
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    encoded = (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(tmp_path, flags, 0o600)
    try:
        view = memoryview(encoded)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp_path, path)
    os.chmod(path, 0o600)
    _fsync_dir(path.parent)


def _validate_claim_store_namespace(claim_dir: Path, *, mode: StoreMode) -> None:
    _ensure_secure_dir(claim_dir, mode=0o700)
    _assert_not_inside_repo(claim_dir)
    ns_file = claim_dir / ".store_namespace.json"
    if ns_file.is_symlink():
        raise JournalPersistenceError(
            "Refusing symlink namespace marker in claim store."
        )
    payload = (json.dumps({"store_namespace": mode}, sort_keys=True) + "\n").encode(
        "utf-8"
    )
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(ns_file, flags, 0o600)
        try:
            os.write(fd, payload)
            os.fsync(fd)
        finally:
            os.close(fd)
        _fsync_dir(claim_dir)
    except FileExistsError:
        existing = json.loads(ns_file.read_text(encoding="utf-8"))
        actual_ns = existing.get("store_namespace")
        if actual_ns != mode:
            raise JournalPersistenceError(
                f"Claim store namespace isolation violation: expected {mode!r}, found {actual_ns!r}."
            ) from None


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def claim_durable_one_shot(
    *,
    claim_dir: Path,
    mode: StoreMode,
    execution_id: str,
    manifest_digest: str,
    qualified_commit: str,
    approval_reference: str,
    approval_provenance: str,
    offline_qualification_evidence_id: str,
) -> tuple[Path, Path, Path, Path]:
    """Atomically and permanently claim one-shot WP-B1 execution across invocations.

    Persists four exclusive claims before any billable HTTP request can execute:
    1. Owner approval reference lock (prevents reuse even on a new commit/manifest).
    2. Owner approval reference + provenance lock.
    3. Execution ID lock.
    4. Full manifest SHA-256 lock.

    Claims are intentionally never released on crash, interruption, or completion.
    """
    _validate_claim_store_namespace(claim_dir, mode=mode)
    norm_ref = approval_reference.strip()
    norm_prov = approval_provenance.strip()
    if not norm_ref or not norm_prov:
        raise JournalPersistenceError(
            "One-shot claim requires non-empty approval reference and provenance."
        )
    if not re.fullmatch(r"[0-9a-f]{64}", manifest_digest):
        raise JournalPersistenceError("One-shot claim requires 64-hex manifest_digest.")

    ref_hash = _sha256_text(norm_ref)
    auth_hash = _sha256_text(f"{norm_ref}\n{norm_prov}")

    ref_claim = claim_dir / f"ref_{ref_hash}.claim.json"
    auth_claim = claim_dir / f"auth_{auth_hash}.claim.json"
    exec_claim = claim_dir / f"exec_{execution_id}.claim.json"
    digest_claim = claim_dir / f"manifest_{manifest_digest}.claim.json"

    claim_payload = (
        json.dumps(
            {
                "store_namespace": mode,
                "execution_id": execution_id,
                "manifest_digest": manifest_digest,
                "qualified_commit": qualified_commit,
                "approval_reference_sha256": ref_hash,
                "approval_auth_sha256": auth_hash,
                "offline_qualification_evidence_id": offline_qualification_evidence_id,
                "claimed_at_utc": _utc_now_iso(),
                "pid": os.getpid(),
                "ppid": os.getppid(),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode("utf-8")

    created: list[Path] = []
    open_flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        open_flags |= os.O_NOFOLLOW

    try:
        for path in (ref_claim, auth_claim, exec_claim, digest_claim):
            if path.is_symlink():
                raise JournalPersistenceError(f"Refusing symlink claim file: {path}")
            fd = os.open(path, open_flags, 0o600)
            try:
                view = memoryview(claim_payload)
                written = 0
                while written < len(view):
                    written += os.write(fd, view[written:])
                os.fsync(fd)
            finally:
                os.close(fd)
            created.append(path)
        _fsync_dir(claim_dir)
    except FileExistsError as exc:
        for path in created:
            path.unlink(missing_ok=True)
        raise FileExistsError(exc.errno, exc.strerror, exc.filename) from None

    return ref_claim, auth_claim, exec_claim, digest_claim


def sanitize_no_secrets(
    payload: Any,
    *,
    forbidden_secrets: tuple[str, ...] = (),
) -> Any:
    """Verify serialized acceptance artifacts contain zero secrets or private prompts."""
    serialized = json.dumps(payload, sort_keys=True)
    for secret in forbidden_secrets:
        cleaned = secret.strip()
        if cleaned and len(cleaned) >= 4 and cleaned in serialized:
            raise JournalPersistenceError(
                "Refusing to persist journal/report containing a configured API secret."
            )
    if _SECRET_SUBSTR_RE.search(serialized):
        raise JournalPersistenceError(
            "Refusing to persist journal/report matching an API key or bearer token pattern."
        )
    return payload


def reconcile_journal(journal_path: Path) -> dict[str, Any]:
    """Reconstruct durable execution state, settlements, and unresolved admissions."""
    events: list[dict[str, Any]] = []
    corrupt_tail_lines: list[str] = []

    if journal_path.exists():
        raw_lines = journal_path.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()
        for idx, line in enumerate(raw_lines, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                corrupt_tail_lines.append(f"line_{idx}:truncated_or_invalid_json")
                continue
            if isinstance(parsed, dict):
                events.append(parsed)

    run_started: dict[str, Any] | None = None
    precheck: dict[str, Any] | None = None
    run_finished: dict[str, Any] | None = None
    admissions: dict[str, dict[str, Any]] = {}
    settlements: dict[str, dict[str, Any]] = {}
    duplicate_settlements: list[dict[str, Any]] = []
    blocked_attempts: list[dict[str, Any]] = []
    scenarios: dict[str, dict[str, Any]] = {}
    scenario_order: list[str] = []

    total_recorded_tokens = 0
    minimum_confirmed_cost_usd = Decimal("0")
    unknown_settlement_count = 0

    for ev in events:
        etype = ev.get("event_type")
        if etype == "RUN_STARTED":
            run_started = ev
        elif etype == "PRECHECK_RECORDED":
            precheck = ev
        elif etype == "SCENARIO_STARTED":
            sid = str(ev.get("submission_id", ""))
            if sid and sid not in scenarios:
                scenario_order.append(sid)
            scenarios[sid] = {
                "submission_id": sid,
                "session_id": ev.get("session_id"),
                "session_label": ev.get("session_label"),
                "expected_cache": ev.get("expected_cache"),
                "started_at_utc": ev.get("timestamp_utc"),
                "status": "STARTED_UNFINISHED",
                "assertions_passed": False,
                "admission_uuids": [],
            }
        elif etype == "LLM_ADMISSION":
            adm_uuid = str(ev.get("admission_uuid", ""))
            admissions[adm_uuid] = ev
            sid = str(ev.get("submission_id") or "")
            if sid in scenarios and adm_uuid not in scenarios[sid]["admission_uuids"]:
                scenarios[sid]["admission_uuids"].append(adm_uuid)
        elif etype == "LLM_SETTLEMENT":
            adm_uuid = str(ev.get("admission_uuid", ""))
            if adm_uuid in settlements:
                duplicate_settlements.append(ev)
            else:
                settlements[adm_uuid] = ev
                if ev.get("usage_status") == "RECORDED":
                    total_recorded_tokens += int(ev.get("total_tokens") or 0)
                    cost_str = ev.get("estimated_cost_usd")
                    if cost_str is not None:
                        minimum_confirmed_cost_usd += Decimal(str(cost_str))
                else:
                    unknown_settlement_count += 1
        elif etype == "LLM_BLOCKED_PRE_SEND":
            blocked_attempts.append(ev)
        elif etype == "SCENARIO_COMPLETED":
            sid = str(ev.get("submission_id", ""))
            prior = scenarios.get(sid, {"submission_id": sid, "admission_uuids": []})
            merged_uuids = list(
                dict.fromkeys(
                    [
                        *prior.get("admission_uuids", []),
                        *(ev.get("admission_uuids") or []),
                    ]
                )
            )
            scenarios[sid] = {
                **prior,
                **{k: v for k, v in ev.items() if k not in {"seq", "event_type"}},
                "completed_at_utc": ev.get("timestamp_utc"),
                "admission_uuids": merged_uuids,
            }
            if sid not in scenario_order:
                scenario_order.append(sid)
        elif etype == "RUN_FINISHED":
            run_finished = ev

    unresolved_admissions: list[dict[str, Any]] = []
    ledger_rows: list[dict[str, Any]] = []
    for adm_uuid, adm in admissions.items():
        settle = settlements.get(adm_uuid)
        if settle is None:
            unresolved_entry = {
                "admission_uuid": adm_uuid,
                "attempt_id": adm.get("attempt_id"),
                "submission_id": adm.get("submission_id"),
                "request_purpose": adm.get("request_purpose"),
                "model_id": adm.get("model_id"),
                "admitted_at_utc": adm.get("timestamp_utc"),
                "status": "UNRESOLVED_ADMISSION",
                "billing_uncertainty": "UNKNOWN_POTENTIAL_COST",
                "estimated_cost_usd": None,
            }
            unresolved_admissions.append(unresolved_entry)
            ledger_rows.append(unresolved_entry)
        else:
            ledger_rows.append(settle)

    has_unknown_potential_cost = bool(
        unresolved_admissions or unknown_settlement_count > 0
    )
    ordered_scenarios = [scenarios[sid] for sid in scenario_order if sid in scenarios]

    return {
        "journal_path": str(journal_path),
        "event_count": len(events),
        "corrupt_tail_lines": corrupt_tail_lines,
        "run_started": run_started,
        "precheck": precheck,
        "run_finished": run_finished,
        "admitted_attempts": len(admissions),
        "settled_attempts": len(settlements),
        "unresolved_admissions": unresolved_admissions,
        "duplicate_settlements": duplicate_settlements,
        "blocked_pre_send_attempts": blocked_attempts,
        "recorded_tokens_total": total_recorded_tokens,
        "minimum_confirmed_cost_usd": f"{minimum_confirmed_cost_usd:.9f}",
        "estimated_cost_status": (
            "UNKNOWN_POTENTIAL_COST"
            if has_unknown_potential_cost
            else "ESTIMATED_FROM_RECORDED_USAGE"
        ),
        "has_unknown_potential_cost": has_unknown_potential_cost,
        "ledger": ledger_rows,
        "scenarios": ordered_scenarios,
    }


class DurableAcceptanceJournal:
    """Append-only crash-safe acceptance journal written atomically with fsync."""

    def __init__(
        self,
        *,
        run_dir: Path,
        execution_id: str,
        manifest_digest: str,
        mode: StoreMode,
        mirror_report_path: Path | None = None,
        forbidden_secrets: tuple[str, ...] = (),
    ) -> None:
        self._mode = mode
        _assert_not_inside_repo(run_dir)
        self._run_dir = _ensure_secure_dir(run_dir, mode=0o700)
        self._journal_path = self._run_dir / "journal.ndjson"
        self._report_path = self._run_dir / "report.json"
        self._mirror_report_path = mirror_report_path
        if mirror_report_path is not None:
            _assert_not_inside_repo(mirror_report_path)
        self._execution_id = execution_id
        self._manifest_digest = manifest_digest
        self._forbidden_secrets = tuple(s for s in forbidden_secrets if s.strip())
        self._lock = threading.Lock()
        self._seq = self._existing_event_count()
        self._extra_report_fields: dict[str, Any] = {}

    @property
    def run_dir(self) -> Path:
        return self._run_dir

    @property
    def journal_path(self) -> Path:
        return self._journal_path

    @property
    def report_path(self) -> Path:
        return self._report_path

    def _existing_event_count(self) -> int:
        if not self._journal_path.exists():
            return 0
        lines = [
            ln
            for ln in self._journal_path.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
            if ln.strip()
        ]
        return len(lines)

    def _append_event(
        self, event_type: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        with self._lock:
            if self._journal_path.is_symlink():
                raise JournalPersistenceError("Refusing symlink journal file.")
            flags = os.O_CREAT | os.O_APPEND | os.O_WRONLY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(self._journal_path, flags, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                try:
                    self._seq = max(self._seq + 1, self._existing_event_count() + 1)
                    record: dict[str, Any] = {
                        "seq": self._seq,
                        "timestamp_utc": _utc_now_iso(),
                        "execution_id": self._execution_id,
                        "event_type": event_type,
                        **payload,
                    }
                    sanitize_no_secrets(
                        record, forbidden_secrets=self._forbidden_secrets
                    )
                    line = (
                        json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n"
                    ).encode("utf-8")
                    view = memoryview(line)
                    written = 0
                    while written < len(view):
                        written += os.write(fd, view[written:])
                    os.fsync(fd)
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
            _fsync_dir(self._run_dir)
            return record

    def set_report_context(self, **fields: Any) -> None:
        sanitize_no_secrets(fields, forbidden_secrets=self._forbidden_secrets)
        with self._lock:
            self._extra_report_fields.update(fields)

    def record_run_started(
        self,
        *,
        qualified_commit: str,
        claim_files: tuple[Path, ...],
        approval_reference: str,
        approval_provenance: str,
        offline_qualification_evidence_id: str,
    ) -> dict[str, Any]:
        return self._append_event(
            "RUN_STARTED",
            {
                "mode": self._mode,
                "manifest_digest": self._manifest_digest,
                "qualified_commit": qualified_commit,
                "claim_files": [str(p) for p in claim_files],
                "approval_reference": approval_reference,
                "approval_provenance": approval_provenance,
                "offline_qualification_evidence_id": offline_qualification_evidence_id,
            },
        )

    def record_precheck(self, precheck_payload: Mapping[str, Any]) -> dict[str, Any]:
        return self._append_event("PRECHECK_RECORDED", dict(precheck_payload))

    def record_scenario_started(
        self,
        *,
        submission_id: str,
        session_id: str,
        session_label: str,
        expected_cache: str,
    ) -> dict[str, Any]:
        return self._append_event(
            "SCENARIO_STARTED",
            {
                "submission_id": submission_id,
                "session_id": session_id,
                "session_label": session_label,
                "expected_cache": expected_cache,
            },
        )

    def record_llm_admission(
        self,
        *,
        admission_uuid: str,
        attempt_id: int,
        submission_id: str | None,
        request_purpose: str,
        method: str,
        url: str,
        model_id: str | None,
    ) -> dict[str, Any]:
        return self._append_event(
            "LLM_ADMISSION",
            {
                "admission_uuid": admission_uuid,
                "attempt_id": attempt_id,
                "submission_id": submission_id,
                "request_purpose": request_purpose,
                "method": method,
                "url": url,
                "model_id": model_id,
                "billing_uncertainty": "UNKNOWN_POTENTIAL_COST",
            },
        )

    def record_llm_settlement(
        self,
        *,
        admission_uuid: str,
        attempt_id: int,
        submission_id: str | None,
        request_purpose: str,
        http_status: int | None,
        usage_status: Literal["RECORDED", "USAGE_UNKNOWN"],
        prompt_tokens: int | None,
        completion_tokens: int | None,
        total_tokens: int | None,
        prompt_cache_hit_tokens: int | None,
        prompt_cache_miss_tokens: int | None,
        cache_split_source: str | None,
        reasoning_tokens: int | None,
        reasoning_tokens_status: str | None,
        estimated_cost_usd: str | None,
        cumulative_admitted_attempts: int,
        cumulative_total_tokens: int,
        cumulative_estimated_cost_usd: str,
        halted: bool,
        note: str,
    ) -> dict[str, Any]:
        uncertainty = (
            "ESTIMATED_FROM_USAGE"
            if usage_status == "RECORDED"
            else "UNKNOWN_POTENTIAL_COST"
        )
        return self._append_event(
            "LLM_SETTLEMENT",
            {
                "admission_uuid": admission_uuid,
                "attempt_id": attempt_id,
                "submission_id": submission_id,
                "request_purpose": request_purpose,
                "http_status": http_status,
                "usage_status": usage_status,
                "billing_uncertainty": uncertainty,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
                "prompt_cache_hit_tokens": prompt_cache_hit_tokens,
                "prompt_cache_miss_tokens": prompt_cache_miss_tokens,
                "cache_split_source": cache_split_source,
                "reasoning_tokens": reasoning_tokens,
                "reasoning_tokens_status": reasoning_tokens_status,
                "estimated_cost_usd": estimated_cost_usd
                if usage_status == "RECORDED"
                else None,
                "cumulative_admitted_attempts": cumulative_admitted_attempts,
                "cumulative_total_tokens": cumulative_total_tokens,
                "cumulative_minimum_cost_usd": cumulative_estimated_cost_usd,
                "halted": halted,
                "note": note,
            },
        )

    def record_llm_blocked(
        self,
        *,
        submission_id: str | None,
        request_purpose: str,
        method: str,
        url: str,
        model_id: str | None,
        reason: str,
        halted: bool,
    ) -> dict[str, Any]:
        return self._append_event(
            "LLM_BLOCKED_PRE_SEND",
            {
                "submission_id": submission_id,
                "request_purpose": request_purpose,
                "method": method,
                "url": url,
                "model_id": model_id,
                "billing_uncertainty": "NOT_TRANSMITTED",
                "reason": reason,
                "halted": halted,
            },
        )

    def record_scenario_completed(
        self,
        scenario_payload: Mapping[str, Any],
        *,
        flush_report: bool = True,
    ) -> dict[str, Any]:
        ev = self._append_event("SCENARIO_COMPLETED", dict(scenario_payload))
        if flush_report:
            self.write_report()
        return ev

    def record_run_finished(
        self,
        *,
        status: Literal["PASSED", "FAILED", "PARTIAL_FAILURE"],
        error: str | None = None,
        stop_receipt: Mapping[str, Any] | None = None,
        extra_report: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        ev = self._append_event(
            "RUN_FINISHED",
            {
                "status": status,
                "error": error,
                "stop_receipt": dict(stop_receipt)
                if stop_receipt is not None
                else None,
            },
        )
        self.write_report(extra_fields=extra_report)
        return ev

    def write_report(
        self,
        *,
        extra_fields: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            reconciled = reconcile_journal(self._journal_path)
            report: dict[str, Any] = {
                "execution_id": self._execution_id,
                "manifest_digest": self._manifest_digest,
                "mode": self._mode,
                **self._extra_report_fields,
                **(dict(extra_fields) if extra_fields else {}),
                **reconciled,
            }
            sanitize_no_secrets(report, forbidden_secrets=self._forbidden_secrets)
            _write_atomic_json(self._report_path, report)
            if (
                self._mirror_report_path is not None
                and self._mirror_report_path != self._report_path
            ):
                _ensure_secure_dir(self._mirror_report_path.parent, mode=0o700)
                tmp_copy = self._mirror_report_path.parent / (
                    f".{self._mirror_report_path.name}.{os.getpid()}.tmp"
                )
                shutil.copyfile(self._report_path, tmp_copy)
                os.chmod(tmp_copy, 0o600)
                os.replace(tmp_copy, self._mirror_report_path)
            return report


def verify_final_journal_for_pass(
    journal_path: Path,
    *,
    guard_snapshot: Mapping[str, Any],
    expected_submission_ids: Sequence[str],
) -> dict[str, Any]:
    """Fail-closed reconciliation gate required before classifying WP-B1 as PASS."""
    reconciled = reconcile_journal(journal_path)
    failures: list[str] = []

    if not journal_path.exists():
        failures.append("missing_journal_file")
    if reconciled["corrupt_tail_lines"]:
        failures.append(f"corrupt_records={len(reconciled['corrupt_tail_lines'])}")
    if reconciled["unresolved_admissions"]:
        failures.append(
            f"unresolved_admissions={len(reconciled['unresolved_admissions'])}"
        )
    if reconciled["duplicate_settlements"]:
        failures.append(
            f"duplicate_settlements={len(reconciled['duplicate_settlements'])}"
        )
    if reconciled["has_unknown_potential_cost"]:
        failures.append("has_unknown_potential_cost=True")
    if reconciled["estimated_cost_status"] != "ESTIMATED_FROM_RECORDED_USAGE":
        failures.append(
            f"estimated_cost_status={reconciled['estimated_cost_status']!r}"
        )
    if guard_snapshot.get("usage_unknown") is not False:
        failures.append("guard_usage_unknown=True")
    if guard_snapshot.get("durable_settlement_failed") is not False:
        failures.append("guard_durable_settlement_failed=True")
    if guard_snapshot.get("has_unresolved_durable_accounting") is not False:
        failures.append("guard_unresolved_durable_accounting=True")
    if int(reconciled["admitted_attempts"]) != int(
        guard_snapshot["admitted_attempts"]
    ) or int(reconciled["admitted_attempts"]) != int(reconciled["settled_attempts"]):
        failures.append(
            f"attempt_mismatch(journal_admitted={reconciled['admitted_attempts']},"
            f"journal_settled={reconciled['settled_attempts']},"
            f"guard={guard_snapshot['admitted_attempts']})"
        )
    if int(reconciled["recorded_tokens_total"]) != int(guard_snapshot["total_tokens"]):
        failures.append(
            f"token_mismatch(journal={reconciled['recorded_tokens_total']},"
            f"guard={guard_snapshot['total_tokens']})"
        )

    scenarios = reconciled["scenarios"]
    actual_ids = [str(s.get("submission_id", "")) for s in scenarios]
    if actual_ids != list(expected_submission_ids):
        failures.append(
            f"scenario_ids_mismatch(actual={actual_ids},expected={list(expected_submission_ids)})"
        )
    not_passed = [
        str(s.get("submission_id", ""))
        for s in scenarios
        if s.get("status") != "PASSED" or s.get("assertions_passed") is not True
    ]
    if not_passed:
        failures.append(f"scenarios_not_passed={not_passed}")

    if failures:
        raise JournalPersistenceError(
            "Final durable journal reconciliation failed PASS gate: "
            + "; ".join(failures)
        )
    return reconciled
