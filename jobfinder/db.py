# jobfinder/db.py
import sqlite3
from datetime import date
from pathlib import Path
from typing import List, Optional, Set, Union

from .models import JobPosting
from .settings import DB_PATH

class JobDatabase:
    """Helper class for managing job postings in SQLite database."""

    def __init__(self, db_path: Union[str, Path] = DB_PATH):
        self.db_path = Path(db_path)
        self._init_db()

    def _init_db(self):
        """Initialize database schema."""
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()

        cur.execute("""
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT NOT NULL,
            source TEXT NOT NULL,
            title TEXT,
            company TEXT,
            location TEXT,
            snippet TEXT,        -- short preview for UI
            full_text TEXT,      -- full job description (for ML)
            first_seen DATE,
            last_seen DATE,
            status TEXT DEFAULT 'new',   -- new / interesting / not_interesting / applied
            applied_date DATE,           -- when you applied (if ever)
            ever_interesting INTEGER DEFAULT 0  -- 1 if you have EVER marked it "interesting"
        );
        """)

        cur.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_url_source
        ON jobs(url, source);
        """)

        cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_jobs_status
        ON jobs(status);
        """)

        conn.commit()
        conn.close()

    def save_job(self, job: JobPosting) -> int:
        """Save or update a job posting. Returns job ID."""
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()

        today = date.today().isoformat()

        cur.execute(
            "SELECT id, first_seen FROM jobs WHERE url = ? AND source = ?",
            (job.url, job.source),
        )
        existing = cur.fetchone()

        if existing:
            job_id, first_seen = existing
            cur.execute(
                """
                UPDATE jobs 
                SET title = ?, company = ?, location = ?, snippet = ?, full_text = ?, last_seen = ?
                WHERE id = ?
                """,
                (job.title, job.company, job.location, job.snippet, job.full_text, today, job_id),
            )
        else:
            cur.execute(
                """
                INSERT INTO jobs (url, source, title, company, location, snippet, full_text, first_seen, last_seen)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.url,
                    job.source,
                    job.title,
                    job.company,
                    job.location,
                    job.snippet,
                    job.full_text,
                    today,
                    today,
                ),
            )
            job_id = cur.lastrowid

        conn.commit()
        conn.close()
        return job_id

    def save_jobs(self, jobs: List[JobPosting]) -> int:
        """Save multiple jobs. Returns number of jobs saved."""
        count = 0
        for job in jobs:
            self.save_job(job)
            count += 1
        return count

    def get_job(self, url: str, source: str) -> Optional[dict]:
        """Get a single job by URL and source."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        cur.execute(
            "SELECT * FROM jobs WHERE url = ? AND source = ?", (url, source)
        )
        row = cur.fetchone()
        conn.close()

        return dict(row) if row else None

    def update_status(self, job_id: int, status: str, applied_date: Optional[str] = None):
        """Update job status. If status is 'applied', optionally set applied_date."""
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()

        if status == "applied":
            if applied_date is None:
                applied_date = date.today().isoformat()
            cur.execute(
                "UPDATE jobs SET status = ?, applied_date = ? WHERE id = ?",
                (status, applied_date, job_id),
            )
        else:
            cur.execute(
                "UPDATE jobs SET status = ? WHERE id = ?",
                (status, job_id),
            )

        conn.commit()
        conn.close()

    def get_jobs_by_status(self, status: str) -> List[dict]:
        """Get all jobs with a specific status."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        cur.execute("SELECT * FROM jobs WHERE status = ? ORDER BY last_seen DESC", (status,))
        rows = cur.fetchall()
        conn.close()

        return [dict(row) for row in rows]

    def get_all_jobs(self, limit: Optional[int] = None) -> List[dict]:
        """Get all jobs, optionally limited."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()

        query = "SELECT * FROM jobs ORDER BY last_seen DESC"
        if limit:
            query += f" LIMIT {limit}"
        cur.execute(query)
        rows = cur.fetchall()
        conn.close()

        return [dict(row) for row in rows]

    def get_existing_urls(self, source: str) -> Set[str]:
        """Get a set of URLs that already exist in the database for a given source.
        Useful for filtering out already-scraped URLs before scraping.
        """
        conn = sqlite3.connect(self.db_path)
        cur = conn.cursor()

        cur.execute("SELECT url FROM jobs WHERE source = ?", (source,))
        urls = {row[0] for row in cur.fetchall()}
        conn.close()

        return urls

    def filter_new_urls(self, urls: List[str], source: str) -> List[str]:
        """Filter a list of URLs to only include those not yet in the database.
        Returns only URLs that haven't been scraped for this source.
        """
        existing = self.get_existing_urls(source)
        return [url for url in urls if url not in existing]
