"""
SQLite database for Jobindex job listings (separate from the main dashboard jobs.db).

Stores one row per job by job_id (e.g. h1647364). Used by the area-based collection
run to build a baseline index; full_description can be filled later by a detail-page pass.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from .settings import JOBINDEX_DB_PATH


def get_connection(db_path: Path | None = None):
    """Return a connection to the Jobindex DB. Caller must close it."""
    path = db_path or JOBINDEX_DB_PATH
    return sqlite3.connect(path)


def init_schema(db_path: Path | None = None) -> None:
    """
    Create tables if they do not exist.

    - jobindex_jobs: one row per job, keyed by job_id (e.g. h1647364).
    - jobindex_runs: optional log of each collection run (started_at, counts, etc.).
    """
    conn = get_connection(db_path)
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS jobindex_jobs (
            job_id TEXT PRIMARY KEY,
            url TEXT NOT NULL,
            source_area TEXT,
            title TEXT,
            company TEXT,
            location TEXT,
            snippet TEXT,
            full_description TEXT,
            view_link TEXT,
            first_seen_at TEXT,
            last_seen_at TEXT,
            triage_status TEXT
        );
    """)
    # Add triage_status if table already existed without it (e.g. from earlier runs)
    try:
        cur.execute("ALTER TABLE jobindex_jobs ADD COLUMN triage_status TEXT")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # column already exists

    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_jobindex_jobs_last_seen
        ON jobindex_jobs(last_seen_at);
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_jobindex_jobs_triage
        ON jobindex_jobs(triage_status);
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS jobindex_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            areas_visited INTEGER DEFAULT 0,
            pages_fetched INTEGER DEFAULT 0,
            jobs_inserted INTEGER DEFAULT 0,
            jobs_updated INTEGER DEFAULT 0,
            notes TEXT
        );
    """)

    conn.commit()
    conn.close()


def upsert_job(
    job_id: str,
    url: str,
    *,
    source_area: str | None = None,
    title: str | None = None,
    company: str | None = None,
    location: str | None = None,
    snippet: str | None = None,
    full_description: str | None = None,
    view_link: str | None = None,
    db_path: Path | None = None,
) -> str:
    """
    Insert a new job or update last_seen_at (and listing fields) if job_id exists.
    Does not overwrite full_description if the existing row already has one and you pass None.
    Returns 'inserted' or 'updated'.
    """
    now = datetime.utcnow().isoformat() + "Z"
    conn = get_connection(db_path)
    cur = conn.cursor()

    cur.execute(
        "SELECT first_seen_at, full_description FROM jobindex_jobs WHERE job_id = ?",
        (job_id,),
    )
    row = cur.fetchone()

    if row is None:
        cur.execute(
            """
            INSERT INTO jobindex_jobs (
                job_id, url, source_area, title, company, location,
                snippet, full_description, view_link, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job_id,
                url,
                source_area or "",
                title or "",
                company or "",
                location or "",
                snippet or "",
                full_description or "",
                view_link or "",
                now,
                now,
            ),
        )
        conn.commit()
        conn.close()
        return "inserted"

    first_seen_at, existing_full = row
    # Update listing fields and last_seen_at; only set full_description if we have a new value
    new_full = full_description if full_description else (existing_full or "")
    cur.execute(
        """
        UPDATE jobindex_jobs SET
            url = ?, source_area = ?, title = ?, company = ?, location = ?,
            snippet = ?, full_description = ?, view_link = ?,
            last_seen_at = ?
        WHERE job_id = ?
        """,
        (
            url,
            source_area or "",
            title or "",
            company or "",
            location or "",
            snippet or "",
            new_full,
            view_link or "",
            now,
            job_id,
        ),
    )
    conn.commit()
    conn.close()
    return "updated"


def upsert_jobs_from_cards(
    cards: list[dict[str, Any]],
    source_area: str | None = None,
    db_path: Path | None = None,
) -> tuple[int, int]:
    """
    Upsert a list of job card dicts (as returned by parse_snapshots.extract_cards).
    Each card must have 'job_id' and 'url'; other keys (title, company, location, snippet, view_link) are optional.
    Returns (inserted_count, updated_count).
    """
    inserted = 0
    updated = 0
    for c in cards:
        job_id = c.get("job_id") or (c.get("url") or "").strip().split("/")[-1]
        if not job_id:
            continue
        url = c.get("url") or ""
        if not url:
            continue
        result = upsert_job(
            job_id,
            url,
            source_area=source_area,
            title=c.get("title"),
            company=c.get("company"),
            location=c.get("location"),
            snippet=c.get("snippet"),
            view_link=c.get("view_link"),
            db_path=db_path,
        )
        if result == "inserted":
            inserted += 1
        else:
            updated += 1
    return inserted, updated


def start_run(db_path: Path | None = None) -> int:
    """Insert a jobindex_runs row and return its id. Call finish_run(id, ...) when done."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    now = datetime.utcnow().isoformat() + "Z"
    cur.execute(
        "INSERT INTO jobindex_runs (started_at) VALUES (?)",
        (now,),
    )
    run_id = cur.lastrowid
    conn.commit()
    conn.close()
    return run_id or 0


def finish_run(
    run_id: int,
    *,
    areas_visited: int = 0,
    pages_fetched: int = 0,
    jobs_inserted: int = 0,
    jobs_updated: int = 0,
    notes: str | None = None,
    db_path: Path | None = None,
) -> None:
    """Update the run row with final counts and finished_at."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    now = datetime.utcnow().isoformat() + "Z"
    cur.execute(
        """
        UPDATE jobindex_runs SET
            finished_at = ?, areas_visited = ?, pages_fetched = ?,
            jobs_inserted = ?, jobs_updated = ?, notes = ?
        WHERE id = ?
        """,
        (now, areas_visited, pages_fetched, jobs_inserted, jobs_updated, notes or "", run_id),
    )
    conn.commit()
    conn.close()


def get_jobs(
    limit: int = 30,
    offset: int = 0,
    triage_status: str | None = None,
    search: str | None = None,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    """List jobindex_jobs for dashboard. triage_status='pending' means NULL or empty (untriaged)."""
    conn = get_connection(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    query = """
        SELECT job_id, url, source_area, title, company, location, snippet,
               full_description, view_link, first_seen_at, last_seen_at, triage_status
        FROM jobindex_jobs
        WHERE 1=1
    """
    params: list = []
    if triage_status is not None:
        if triage_status == "pending":
            query += " AND (triage_status IS NULL OR TRIM(COALESCE(triage_status,'')) = '')"
        else:
            query += " AND triage_status = ?"
            params.append(triage_status)
    if search:
        like = f"%{search}%"
        query += " AND (title LIKE ? OR company LIKE ? OR location LIKE ? OR snippet LIKE ?)"
        params.extend([like, like, like, like])
    query += " ORDER BY last_seen_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    cur.execute(query, params)
    rows = cur.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_jobindex_counts(db_path: Path | None = None) -> dict[str, int]:
    """Count by triage_status for dashboard. Keys: pending, interesting, not_interesting, total."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute(
        """
        SELECT COALESCE(NULLIF(TRIM(triage_status), ''), 'pending') AS s, COUNT(*) AS c
        FROM jobindex_jobs
        GROUP BY s
        """
    )
    by_status: dict[str, int] = {"pending": 0, "interesting": 0, "not_interesting": 0}
    for row in cur.fetchall():
        s = (row[0] or "pending").lower()
        if s not in by_status:
            by_status[s] = 0
        by_status[s] = row[1]
    cur.execute("SELECT COUNT(*) FROM jobindex_jobs")
    by_status["total"] = cur.fetchone()[0]
    conn.close()
    return by_status


def update_triage(job_id: str, triage_status: str, db_path: Path | None = None) -> None:
    """Set triage_status for one job (e.g. 'not_interesting', 'interesting')."""
    conn = get_connection(db_path)
    cur = conn.cursor()
    cur.execute("UPDATE jobindex_jobs SET triage_status = ? WHERE job_id = ?", (triage_status, job_id))
    conn.commit()
    conn.close()


def update_triage_batch(job_ids: list[str], triage_status: str, db_path: Path | None = None) -> int:
    """Set triage_status for multiple jobs. Returns number updated."""
    if not job_ids:
        return 0
    conn = get_connection(db_path)
    cur = conn.cursor()
    placeholders = ",".join("?" * len(job_ids))
    cur.execute(
        f"UPDATE jobindex_jobs SET triage_status = ? WHERE job_id IN ({placeholders})",
        [triage_status] + job_ids,
    )
    n = cur.rowcount
    conn.commit()
    conn.close()
    return n or 0
