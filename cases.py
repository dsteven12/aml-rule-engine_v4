"""Group active alerts into customer cases and manage case lifecycle transitions."""

from datetime import datetime, timezone
import sqlite3
from typing import Any
import uuid

SEVERITY_RANK = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
VALID_CASE_STATUSES = frozenset({"OPEN", "IN_REVIEW", "CLOSED"})
VALID_DISPOSITIONS = frozenset({"CLOSED_NO_ACTION", "SAR_ESCALATED", "FALSE_POSITIVE"})


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _higher_severity(current: str, candidate: str) -> str:
    """Return the higher-ranked severity label between current and candidate."""
    if SEVERITY_RANK.get(candidate, 0) > SEVERITY_RANK.get(current, 0):
        return candidate
    return current


def route_alerts_to_cases(conn: sqlite3.Connection) -> dict[str, int]:
    """Group unlinked ACTIVE alerts by customer into OPEN or IN_REVIEW cases."""
    unlinked = conn.execute(
        """
        SELECT alert_id, customer_id, severity
        FROM alerts
        WHERE case_id IS NULL AND mode = 'ACTIVE'
        ORDER BY created_at ASC, alert_id ASC
        """
    ).fetchall()

    now_utc = _utc_now_iso()
    cases_opened = 0
    alerts_linked = 0

    for alert in unlinked:
        customer_id = alert["customer_id"]
        existing = conn.execute(
            """
            SELECT case_id, severity
            FROM cases
            WHERE customer_id = ? AND status IN ('OPEN', 'IN_REVIEW')
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (customer_id,),
        ).fetchone()

        if existing is not None:
            case_id = existing["case_id"]
            new_severity = _higher_severity(existing["severity"], alert["severity"])
            conn.execute(
                """
                UPDATE cases
                SET severity = ?, updated_at = ?
                WHERE case_id = ?
                """,
                (new_severity, now_utc, case_id),
            )
        else:
            case_id = f"CASE-{uuid.uuid4().hex[:8].upper()}"
            conn.execute(
                """
                INSERT INTO cases (
                    case_id, customer_id, status, severity,
                    assignee, disposition, notes, created_at, updated_at
                )
                VALUES (?, ?, 'OPEN', ?, NULL, NULL, NULL, ?, ?)
                """,
                (case_id, customer_id, alert["severity"], now_utc, now_utc),
            )
            cases_opened += 1

        conn.execute(
            "UPDATE alerts SET case_id = ? WHERE alert_id = ?",
            (case_id, alert["alert_id"]),
        )
        alerts_linked += 1

    conn.commit()
    return {"cases_opened": cases_opened, "alerts_linked": alerts_linked}


def list_cases(
    conn: sqlite3.Connection, status: str | None = None
) -> list[dict[str, Any]]:
    """Return cases ordered by severity rank descending and creation time ascending."""
    if status is not None:
        normalized_status = status.upper()
        if normalized_status not in VALID_CASE_STATUSES:
            raise ValueError(f"invalid case status: {status!r}")
        rows = conn.execute(
            "SELECT * FROM cases WHERE status = ?", (normalized_status,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM cases").fetchall()

    cases_list = [dict(row) for row in rows]
    cases_list.sort(
        key=lambda c: (-SEVERITY_RANK.get(c["severity"], 0), c["created_at"])
    )
    return cases_list


def get_case_detail(conn: sqlite3.Connection, case_id: str) -> dict[str, Any] | None:
    """Return one case with all linked alerts, or None if not found."""
    case_row = conn.execute(
        "SELECT * FROM cases WHERE case_id = ?", (case_id,)
    ).fetchone()
    if case_row is None:
        return None

    alert_rows = conn.execute(
        "SELECT * FROM alerts WHERE case_id = ? ORDER BY created_at ASC, alert_id ASC",
        (case_id,),
    ).fetchall()
    return {
        **dict(case_row),
        "alerts": [dict(a) for a in alert_rows],
    }


def update_case(
    conn: sqlite3.Connection,
    case_id: str,
    status: str | None = None,
    assignee: str | None = None,
    disposition: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Update case status, assignee, disposition, or notes with lifecycle validation."""
    existing = conn.execute(
        "SELECT * FROM cases WHERE case_id = ?", (case_id,)
    ).fetchone()
    if existing is None:
        raise ValueError(f"case not found: {case_id}")

    next_status = status.upper() if status is not None else existing["status"]
    if next_status not in VALID_CASE_STATUSES:
        raise ValueError(f"invalid case status: {next_status!r}")

    next_disposition = (
        disposition.upper() if disposition is not None else existing["disposition"]
    )
    if next_status == "CLOSED":
        if next_disposition not in VALID_DISPOSITIONS:
            raise ValueError(
                "closing a case requires a valid disposition: "
                + ", ".join(sorted(VALID_DISPOSITIONS))
            )

    next_assignee = assignee if assignee is not None else existing["assignee"]
    next_notes = notes if notes is not None else existing["notes"]
    now_utc = _utc_now_iso()

    conn.execute(
        """
        UPDATE cases
        SET status = ?, assignee = ?, disposition = ?, notes = ?, updated_at = ?
        WHERE case_id = ?
        """,
        (next_status, next_assignee, next_disposition, next_notes, now_utc, case_id),
    )
    conn.commit()
    return dict(
        conn.execute("SELECT * FROM cases WHERE case_id = ?", (case_id,)).fetchone()
    )
