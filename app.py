import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from typing import Optional, Type, Dict, List, Tuple, NamedTuple, Protocol

import pandas as pd
import streamlit as st
import streamlit_hotkeys as hotkeys
import streamlit.components.v1 as components


from jobfinder.settings import DB_PATH, JOBINDEX_DB_PATH
from jobfinder.db import JobDatabase
from jobfinder.jobindex_db import (
    init_schema as init_jobindex_schema,
    get_jobs as get_jobindex_jobs_list,
    get_jobindex_counts,
    get_jobindex_cluster_counts,
    get_interesting_companies,
    add_interesting_company,
    remove_interesting_company,
    get_last_run_summary as get_jobindex_last_run_summary,
    update_triage as update_jobindex_triage_one,
    update_triage_batch as update_jobindex_triage_batch,
)
from jobfinder.scrapers.it_jobbank import ScraperItJobbank

DB_PATH = str(DB_PATH)
JOBINDEX_DB_PATH = str(JOBINDEX_DB_PATH)
init_jobindex_schema(JOBINDEX_DB_PATH)
JobDatabase(DB_PATH)

from datetime import datetime

def _now_iso():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def init_watchlist_table():
    """Ensure watchlist tables exist (companies + scraped jobs)."""
    conn = get_connection()
    with closing(conn.cursor()) as cur:
        # Main watchlist: one row per company / site we watch.
        cur.execute(
            """
        CREATE TABLE IF NOT EXISTS watchlist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            url TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_clicked TEXT,
            scraper_key TEXT
        );
        """
        )
        # Backwards-compat: add scraper_key if table existed without it.
        try:
            cur.execute("ALTER TABLE watchlist ADD COLUMN scraper_key TEXT")
        except sqlite3.OperationalError:
            # Column already exists.
            pass

        # Jobs per watchlist entry: one master table keyed by (company_id, job_key).
        cur.execute(
            """
        CREATE TABLE IF NOT EXISTS watchlist_jobs (
            company_id INTEGER NOT NULL,
            job_key TEXT NOT NULL,
            title TEXT,
            url TEXT,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            is_new INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (company_id, job_key),
            FOREIGN KEY (company_id) REFERENCES watchlist(id) ON DELETE CASCADE
        );
        """
        )
        cur.execute(
            """
        CREATE INDEX IF NOT EXISTS idx_watchlist_jobs_company_new
        ON watchlist_jobs(company_id, is_new);
        """
        )
    conn.commit()

def add_watch_item(name: str, url: str):
    name = (name or "").strip()
    url = (url or "").strip()
    if not name or not url:
        return
    conn = get_connection()
    with closing(conn.cursor()) as cur:
        cur.execute(
            """
            INSERT INTO watchlist (name, url, created_at, last_clicked)
            VALUES (?, ?, ?, NULL)
            ON CONFLICT(name) DO UPDATE SET
                url = excluded.url
            """,
            (name, url, _now_iso()),
        )
    conn.commit()

def mark_watch_clicked(item_id: int):
    conn = get_connection()
    with closing(conn.cursor()) as cur:
        cur.execute("UPDATE watchlist SET last_clicked = ? WHERE id = ?", (_now_iso(), item_id))
    conn.commit()

def get_watchlist_rows():
    conn = get_connection()
    with closing(conn.cursor()) as cur:
        cur.execute("SELECT id, name, url, last_clicked, scraper_key FROM watchlist")
        rows = [dict(r) for r in cur.fetchall()]

    # sort: never clicked first, then oldest clicked first -> recent at bottom
    rows.sort(key=lambda r: (r["last_clicked"] or "0000-00-00 00:00:00", (r["name"] or "").lower()))
    return rows

import streamlit.components.v1 as components
from datetime import datetime

def js_open_new_tab(url: str):
    nonce = int(datetime.now().timestamp() * 1_000_000)

    html = f"""
    <script>
      (function() {{
        const url = {url!r};
        // nonce i DOM for å tvinge nytt innhold
        const nonce = "{nonce}";
        window.open(url, "_blank", "noopener,noreferrer");
      }})();
    </script>
    """
    # ⚠️ IKKE key= ... for gamle streamlit
    components.html(html, height=0, width=0)


# ---------- CONFIG: Focus actions + hotkeys ----------

FOCUS_ACTIONS = [
    ("⭐ Interesting", "interesting", "btn-green", "j"),
    ("🚫 Not interesting", "not_interesting", "btn-red", "n"),
    ("📨 Applied", "applied", "btn-blue", "a"),
]

FOCUS_HOTKEY_BINDINGS = [
    hotkeys.hk("do_interesting", "j", help="Set Interesting"),
    hotkeys.hk("do_not_interesting", "n", help="Set Not interesting"),
    hotkeys.hk("do_applied", "a", help="Set Applied"),
    hotkeys.hk("nav_prev", "ArrowLeft", help="Prev job"),
    hotkeys.hk("nav_next", "ArrowRight", help="Next job"),
]

STATUSES = ["new", "interesting", "not_interesting", "applied"]

# ---------- SCRAPER REGISTRY (ready for more later) ----------

@dataclass(frozen=True)
class ScraperSpec:
    key: str
    label: str
    cls: Type
    default_sitemap_url: str

SCRAPERS: Dict[str, ScraperSpec] = {
    "it_jobbank": ScraperSpec(
        key="it_jobbank",
        label="it-jobbank.dk (sitemap)",
        cls=ScraperItJobbank,
        default_sitemap_url="https://www.it-jobbank.dk/sitemap.gz",
    ),
}

# ---------- Watchlist scraper interface + runner ----------

class WatchlistJob(NamedTuple):
    job_key: str  # stable ID or URL
    title: str
    url: str


class WatchlistScraper(Protocol):
    def fetch_jobs(self, base_url: str) -> List[WatchlistJob]:
        ...


class NoopWatchlistScraper:
    """Placeholder scraper that returns no jobs."""

    def fetch_jobs(self, base_url: str) -> List[WatchlistJob]:  # noqa: ARG002
        return []


class EYDenmarkScraper:
    """
    Watchlist scraper for EY Denmark search pages.

    Expects a URL like:
      https://careers.ey.com/ey/search/?createNewAlert=false&q=denmark&...
    and extracts job links from the results table.
    """

    BASE = "https://careers.ey.com"

    def fetch_jobs(self, base_url: str) -> List[WatchlistJob]:
        import requests
        from bs4 import BeautifulSoup

        try:
            resp = requests.get(base_url, timeout=20)
            resp.raise_for_status()
        except Exception:
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        jobs: List[WatchlistJob] = []
        seen: set[str] = set()

        # EY uses a results table; job links contain "/ey/job/" in href.
        for a in soup.select('a[href*="/ey/job/"]'):
            title = (a.get_text(strip=True) or "").strip()
            href = (a.get("href") or "").strip()
            if not title or not href:
                continue
            if href.startswith("/"):
                url = self.BASE + href
            else:
                url = href
            job_key = url  # stable enough for watchlist purposes
            if job_key in seen:
                continue
            seen.add(job_key)
            jobs.append(WatchlistJob(job_key=job_key, title=title, url=url))

        return jobs


class InitiateCareersScraper:
    """
    Watchlist scraper for Initiate's careers page.

    Expects a URL like:
      https://initiate.dk/karriere-muligheder/
    and extracts bullet-point positions under the
    "Ledige stillinger ved Initiate" section.
    """

    def fetch_jobs(self, base_url: str) -> List[WatchlistJob]:
        import requests
        from bs4 import BeautifulSoup

        try:
            resp = requests.get(base_url, timeout=20)
            resp.raise_for_status()
        except Exception:
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        jobs: List[WatchlistJob] = []
        seen: set[str] = set()

        # Find the heading for "Ledige stillinger ved Initiate"
        heading = soup.find(
            lambda tag: tag.name in ("h2", "h3")
            and "ledige stillinger ved initiate" in (tag.get_text(strip=True) or "").lower()
        )
        if not heading:
            return []

        # Look for the next list (ul/ol) after the heading.
        list_tag = heading.find_next(lambda tag: tag.name in ("ul", "ol"))
        if not list_tag:
            return []

        for li in list_tag.find_all("li", recursive=False):
            text = (li.get_text(" ", strip=True) or "").strip()
            if not text:
                continue
            a = li.find("a")
            href = (a.get("href") or "").strip() if a else ""
            url = href or base_url  # fall back to page URL if no specific link
            job_key = url + "::" + text  # combine to make a stable-ish key
            if job_key in seen:
                continue
            seen.add(job_key)
            jobs.append(WatchlistJob(job_key=job_key, title=text, url=url))

        return jobs


class EmagineJobsScraper:
    """
    Watchlist scraper for emagine's jobs listing page.

    Expects a URL like:
      https://portal.emagine.org/jobs/all
    and extracts job links from the listing.
    """

    BASE = "https://portal.emagine.org"

    def fetch_jobs(self, base_url: str) -> List[WatchlistJob]:
        import requests
        from bs4 import BeautifulSoup

        try:
            resp = requests.get(base_url, timeout=20)
            resp.raise_for_status()
        except Exception:
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        jobs: List[WatchlistJob] = []
        seen: set[str] = set()

        # Heuristic: job detail links contain "/jobs/" but are not the main "/jobs/all" listing.
        for a in soup.select('a[href*="/jobs/"]'):
            href = (a.get("href") or "").strip()
            if not href:
                continue
            if href.rstrip("/").endswith("/jobs/all"):
                continue
            title = (a.get_text(strip=True) or "").strip()
            if not title:
                continue
            if href.startswith("/"):
                url = self.BASE + href
            else:
                url = href
            job_key = url
            if job_key in seen:
                continue
            seen.add(job_key)
            jobs.append(WatchlistJob(job_key=job_key, title=title, url=url))

        return jobs


WATCHLIST_SCRAPERS: Dict[str, WatchlistScraper] = {
    "noop": NoopWatchlistScraper(),
    "ey_denmark": EYDenmarkScraper(),
    "initiate_karriere": InitiateCareersScraper(),
    "emagine_all": EmagineJobsScraper(),
}


def _upsert_watchlist_jobs(company_id: int, jobs: List[WatchlistJob]):
    """Upsert jobs for one company into watchlist_jobs.

    - New (company_id, job_key) rows get is_new = 1.
    - Existing rows keep their is_new flag; we only update title/url/last_seen_at.
    """
    if not jobs:
        return
    conn = get_connection()
    now = _now_iso()
    with closing(conn.cursor()) as cur:
        for j in jobs:
            cur.execute(
                """
                INSERT INTO watchlist_jobs (company_id, job_key, title, url, first_seen_at, last_seen_at, is_new)
                VALUES (?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(company_id, job_key) DO UPDATE SET
                    title = excluded.title,
                    url = excluded.url,
                    last_seen_at = excluded.last_seen_at
                """,
                (company_id, j.job_key, j.title, j.url, now, now),
            )
    conn.commit()


def mark_watchlist_company_seen(company_id: int):
    """Mark all jobs for a company as seen (is_new = 0)."""
    conn = get_connection()
    with closing(conn.cursor()) as cur:
        cur.execute("UPDATE watchlist_jobs SET is_new = 0 WHERE company_id = ?", (company_id,))
    conn.commit()


def get_watchlist_new_jobs(company_id: int, limit: int = 10) -> tuple[int, List[dict]]:
    """Return (total_new_count, newest_rows) for a company."""
    conn = get_connection()
    with closing(conn.cursor()) as cur:
        cur.execute(
            "SELECT COUNT(*) FROM watchlist_jobs WHERE company_id = ? AND is_new = 1",
            (company_id,),
        )
        total = int(cur.fetchone()[0])
        cur.execute(
            """
            SELECT title, url
            FROM watchlist_jobs
            WHERE company_id = ? AND is_new = 1
            ORDER BY first_seen_at DESC
            LIMIT ?
            """,
            (company_id, limit),
        )
        rows = [dict(r) for r in cur.fetchall()]
    return total, rows


def run_watchlist_check() -> dict:
    """Run all configured watchlist scrapers and upsert results."""
    rows = get_watchlist_rows()
    companies_checked = 0
    total_jobs = 0
    for r in rows:
        scraper_key = (r.get("scraper_key") or "").strip()
        # Auto-detect some common sites if no explicit scraper_key is set.
        if not scraper_key:
            url = (r.get("url") or "").lower()
            if "careers.ey.com/ey/search" in url:
                scraper_key = "ey_denmark"
            elif "initiate.dk/karriere-muligheder" in url:
                scraper_key = "initiate_karriere"
            elif "portal.emagine.org/jobs/all" in url:
                scraper_key = "emagine_all"
        if not scraper_key:
            scraper_key = "noop"
        scraper = WATCHLIST_SCRAPERS.get(scraper_key, WATCHLIST_SCRAPERS["noop"])
        jobs = scraper.fetch_jobs(r["url"])
        _upsert_watchlist_jobs(int(r["id"]), jobs)
        companies_checked += 1
        total_jobs += len(jobs)
    return {"companies": companies_checked, "jobs": total_jobs}

# ---------- DB HELPERS (for UI browsing) ----------

@st.cache_resource
def get_connection():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn

init_watchlist_table()

def get_jobs(status: str, source: str | None = None, search: str | None = None, limit: int = 200):
    conn = get_connection()
    with closing(conn.cursor()) as cur:
        query = """
            SELECT id, url, source, title, company, location, snippet, full_text,
                   first_seen, last_seen, status, applied_date, ever_interesting
            FROM jobs
            WHERE status = ?
        """
        params: list = [status]

        if source:
            query += " AND source = ?"
            params.append(source)

        if search:
            like = f"%{search}%"
            query += """
                AND (
                    title LIKE ? OR
                    company LIKE ? OR
                    location LIKE ? OR
                    snippet LIKE ? OR
                    full_text LIKE ?
                )
            """
            params.extend([like, like, like, like, like])

        query += " ORDER BY first_seen DESC LIMIT ?"
        params.append(limit)

        cur.execute(query, params)
        rows = cur.fetchall()

    return pd.DataFrame.from_records([dict(r) for r in rows])


def update_job_status(job_id: int, new_status: str):
    conn = get_connection()
    today = date.today().isoformat()

    with closing(conn.cursor()) as cur:
        if new_status == "interesting":
            cur.execute(
                "UPDATE jobs SET status = ?, ever_interesting = 1 WHERE id = ?",
                (new_status, job_id),
            )
        elif new_status == "applied":
            cur.execute(
                """
                UPDATE jobs
                SET status = ?, applied_date = COALESCE(applied_date, ?)
                WHERE id = ?
                """,
                (new_status, today, job_id),
            )
        else:
            cur.execute("UPDATE jobs SET status = ? WHERE id = ?", (new_status, job_id))

    conn.commit()


def get_sources():
    conn = get_connection()
    with closing(conn.cursor()) as cur:
        cur.execute("SELECT DISTINCT source FROM jobs ORDER BY source")
        return [r[0] for r in cur.fetchall()]


@st.cache_data(ttl=30)
def get_sources_cached():
    return get_sources()


@st.cache_data(ttl=10)
def get_jobs_cached(db_version: int, status: str, source: str | None, search: str | None, limit: int):
    _ = db_version
    return get_jobs(status=status, source=source, search=search, limit=limit)


def get_job_by_id(job_id: int) -> dict | None:
    conn = get_connection()
    with closing(conn.cursor()) as cur:
        cur.execute(
            """
            SELECT id, url, source, title, company, location, snippet, full_text,
                   first_seen, last_seen, status, applied_date, ever_interesting
            FROM jobs
            WHERE id = ?
            """,
            (job_id,),
        )
        row = cur.fetchone()
        return dict(row) if row else None


@st.cache_data(ttl=10)
def get_status_counts_cached(db_version: int):
    _ = db_version
    conn = get_connection()
    counts = {s: 0 for s in STATUSES}
    total = 0
    with closing(conn.cursor()) as cur:
        cur.execute("SELECT status, COUNT(*) AS c FROM jobs GROUP BY status")
        for status, c in cur.fetchall():
            if status in counts:
                counts[status] = int(c)
            total += int(c)
    counts["total"] = total
    return counts


# ---------- STREAMLIT UI ----------

st.set_page_config(page_title="Job Overview", layout="wide")

st.markdown(
    """
<style>
.block-container { padding-top: 4rem; padding-bottom: 2rem; }

div.stButton > button {
    padding: 0.35rem 0.6rem;
    border-radius: 10px;
    border: 0;
    font-weight: 600;
    white-space: nowrap;
}

.btn-green  div.stButton > button { background: #1f7a1f; color: white; }
.btn-red    div.stButton > button { background: #b3261e; color: white; }
.btn-blue   div.stButton > button { background: #1a73e8; color: white; }
.btn-gray   div.stButton > button { background: #555; color: white; }

.btn-green div.stButton > button:disabled,
.btn-red   div.stButton > button:disabled,
.btn-blue  div.stButton > button:disabled,
.btn-gray  div.stButton > button:disabled { opacity: 0.35; }
</style>
""",
    unsafe_allow_html=True,
)

# --- session state ---
if "hidden_ids" not in st.session_state:
    st.session_state.hidden_ids = set()
if "db_version" not in st.session_state:
    st.session_state.db_version = 0
if "active_view" not in st.session_state:
    st.session_state.active_view = "focus"

# Focus state
if "focus_status" not in st.session_state:
    st.session_state.focus_status = "new"
if "focus_ids" not in st.session_state:
    st.session_state.focus_ids = []
if "focus_pos" not in st.session_state:
    st.session_state.focus_pos = 0
if "focus_last_filters" not in st.session_state:
    st.session_state.focus_last_filters = None
if "focus_force_reload" not in st.session_state:
    st.session_state.focus_force_reload = False

# Jobindex view state (pagination, search, multi-select)
if "jobindex_page" not in st.session_state:
    st.session_state.jobindex_page = 0
if "jobindex_triage_filter" not in st.session_state:
    st.session_state.jobindex_triage_filter = "pending"
if "jobindex_search" not in st.session_state:
    st.session_state.jobindex_search = ""
if "jobindex_search_scope" not in st.session_state:
    st.session_state.jobindex_search_scope = "both"
if "jobindex_selected_ids" not in st.session_state:
    st.session_state.jobindex_selected_ids = set()

# Platform (which data source to view)
if "platform" not in st.session_state:
    st.session_state.platform = "main"

# Scraper state
if "scraper_selected" not in st.session_state:
    st.session_state.scraper_selected = "it_jobbank"
if "scraper_stop" not in st.session_state:
    st.session_state.scraper_stop = False
if "scraper_last_status" not in st.session_state:
    st.session_state.scraper_last_status = None  # dict snapshot


# ---------- Sidebar (platform + view + overview) ----------

with st.sidebar:
    platform = st.radio(
        "Platform",
        options=["main", "jobindex"],
        format_func=lambda x: "Main (it-jobbank)" if x == "main" else "Jobindex",
        key="platform",
        horizontal=True,
    )

    if platform == "main":
        counts = get_status_counts_cached(st.session_state.db_version)
    else:
        try:
            jcounts = get_jobindex_counts(JOBINDEX_DB_PATH)
            counts = {
                "total": jcounts.get("total", 0),
                "new": jcounts.get("pending", 0),
                "interesting": jcounts.get("interesting", 0),
                "not_interesting": jcounts.get("not_interesting", 0),
                "applied": 0,
            }
        except Exception:
            counts = {"total": 0, "new": 0, "interesting": 0, "not_interesting": 0, "applied": 0}

    st.subheader("Overview")
    st.metric("Total", counts.get("total", 0))
    c1, c2 = st.columns(2)
    with c1:
        st.metric("New", counts.get("new", 0))
        st.metric("Not", counts.get("not_interesting", 0))
    with c2:
        st.metric("Interesting", counts.get("interesting", 0))
        st.metric("Applied", counts.get("applied", 0))

    st.divider()
    st.subheader("View")
    view_labels = {
        "focus": "🎯 Focus (1-by-1)",
        "new": "🆕 New",
        "interesting": "⭐ Interesting",
        "not_interesting": "🙅 Not interesting",
        "applied": "📨 Applied",
        "scrapers": "🕷️ Scrapers",
        "watchlist": "🏢 Company watchlist",
    }

    st.radio(
        "Choose view",
        options=list(view_labels.keys()),
        format_func=lambda k: view_labels[k],
        key="active_view",
        label_visibility="collapsed",
    )

    limit = st.slider(
        "Jobs per page",
        min_value=20,
        max_value=300,
        value=50,
        step=10,
        key="filter_limit",
    )

    if platform == "jobindex":
        st.divider()
        st.subheader("Jobindex")
        st.text_input("Search", value=st.session_state.get("jobindex_search", ""), key="jobindex_search", placeholder="e.g. data analyst")
        st.radio(
            "Search in",
            options=["title", "description", "both"],
            format_func=lambda x: {"title": "Title", "description": "Desc", "both": "Both"}[x],
            key="jobindex_search_scope",
            horizontal=True,
        )
        cluster_counts = get_jobindex_cluster_counts(top_n=15, db_path=JOBINDEX_DB_PATH)
        cluster_options = ["All clusters"] + [
            f"{label} ({c})" if label else f"Cluster {cid} ({c})" for cid, c, label in cluster_counts
        ]
        st.selectbox(
            "Cluster",
            options=range(len(cluster_options)),
            format_func=lambda i: cluster_options[i],
            key="jobindex_cluster_select",
        )

    st.divider()
    st.subheader("Focus mode")
    st.selectbox("Queue (status)", options=STATUSES, key="focus_status")
    focus_limit = st.slider(
        "Hvor mange i køen (max)",
        min_value=20,
        max_value=1000,
        value=200,
        step=20,
        key="focus_limit",
    )

    def _force_focus_reload():
        st.session_state.focus_force_reload = True
        st.session_state.focus_ids = []
        st.session_state.focus_pos = 0
        st.session_state.focus_last_filters = None

    st.button("🔄 Reload focus queue", on_click=_force_focus_reload)


# ---------- Focus view helpers ----------

def ensure_focus_queue(selected_source: str | None, search_text: str | None, focus_limit: int):
    filters_key = (st.session_state.focus_status, selected_source, search_text, focus_limit)
    if (
        (not st.session_state.focus_force_reload)
        and st.session_state.focus_ids
        and st.session_state.focus_last_filters == filters_key
    ):
        return

    dfq = get_jobs_cached(
        st.session_state.db_version,
        st.session_state.focus_status,
        selected_source,
        search_text,
        focus_limit,
    )
    st.session_state.focus_ids = [int(x) for x in dfq["id"].tolist()] if not dfq.empty else []
    st.session_state.focus_pos = 0
    st.session_state.focus_last_filters = filters_key
    st.session_state.focus_force_reload = False


def focus_apply(job_id: int, new_status: str):
    update_job_status(job_id, new_status)
    st.session_state.db_version += 1
    st.session_state.focus_pos += 1
    st.rerun()


def render_focus(container, selected_source, search_text, focus_limit):
    ensure_focus_queue(selected_source, search_text, focus_limit)

    ids = st.session_state.focus_ids
    pos = st.session_state.focus_pos

    if not ids:
        container.info("Ingen jobber i denne køen med valgt filter.")
        return

    if pos >= len(ids):
        container.success("✅ Ferdig! Du har gått gjennom hele køen.")
        if container.button("🔁 Start from beginning"):
            st.session_state.focus_pos = 0
            st.rerun()
        return

    job_id = ids[pos]
    job = get_job_by_id(job_id)

    if not job:
        st.session_state.focus_pos += 1
        st.rerun()

    hotkeys.activate(FOCUS_HOTKEY_BINDINGS, key="focus", debug=False)

    if hotkeys.pressed("nav_prev", key="focus"):
        st.session_state.focus_pos = max(pos - 1, 0)
        st.rerun()
    if hotkeys.pressed("nav_next", key="focus"):
        st.session_state.focus_pos = min(pos + 1, len(ids) - 1)
        st.rerun()

    if hotkeys.pressed("do_interesting", key="focus"):
        focus_apply(job_id, "interesting")
    if hotkeys.pressed("do_not_interesting", key="focus"):
        focus_apply(job_id, "not_interesting")
    if hotkeys.pressed("do_applied", key="focus"):
        focus_apply(job_id, "applied")

    title = job.get("title") or "(no title)"
    company = job.get("company") or "(no company)"
    location = job.get("location") or "N/A"
    source = job.get("source") or ""
    url = job.get("url") or ""
    snippet = job.get("snippet") or ""
    full_text = job.get("full_text") or ""

    left, right = container.columns([8, 4], vertical_alignment="top")

    with left:
        st.markdown(f"### {title}")
        st.markdown(f"**{company}** · {location} · `{source}`")
        st.markdown(f"[Open job posting]({url})")
        meta = f"First seen: {job.get('first_seen')} · Last seen: {job.get('last_seen')}"
        if job.get("status") == "applied":
            meta += f" · Applied: {job.get('applied_date') or 'N/A'}"
        st.caption(meta)

    with right:
        btn_cols = st.columns(len(FOCUS_ACTIONS), gap="small")
        for col, (label, new_status, css_class, hk) in zip(btn_cols, FOCUS_ACTIONS):
            with col:
                st.markdown(f'<div class="{css_class}">', unsafe_allow_html=True)
                clicked = st.button(f"{label} ({hk})", use_container_width=True, key=f"focus_{new_status}_{job_id}")
                st.markdown("</div>", unsafe_allow_html=True)
                if clicked:
                    focus_apply(job_id, new_status)

        nav1, nav2 = st.columns(2, gap="small")
        with nav1:
            if st.button("⬅ Prev", use_container_width=True, key=f"focus_prev_{job_id}", disabled=(pos == 0)):
                st.session_state.focus_pos = max(pos - 1, 0)
                st.rerun()
        with nav2:
            if st.button("Next ➡", use_container_width=True, key=f"focus_next_{job_id}", disabled=(pos >= len(ids) - 1)):
                st.session_state.focus_pos = min(pos + 1, len(ids) - 1)
                st.rerun()

    if snippet:
        st.markdown("#### Snippet")
        st.write(snippet)

    if full_text:
        with st.expander("Full text", expanded=False):
            st.write(full_text)


# ---------- List view ----------

def render_jobs_table(status: str, container, selected_source, search_text, limit):
    df = get_jobs_cached(st.session_state.db_version, status, selected_source, search_text, limit)
    container.caption(f"Showing {len(df)} job(s)")

    if df.empty:
        container.info("No jobs found for this view.")
        return

    for i, (_, row) in enumerate(df.iterrows(), start=1):
        title = row.get("title", "") or "(no title)"
        company = row.get("company", "") or "(no company)"
        location = row.get("location", "") or "N/A"
        url = row.get("url", "")
        source = row.get("source", "")
        job_id = int(row["id"])

        if job_id in st.session_state.hidden_ids:
            continue

        left, right = container.columns([8, 4], vertical_alignment="top")

        with left:
            st.markdown(f"### #{i}  {title}")
            st.markdown(f"**{company}** · {location} · `{source}`")
            st.markdown(f"[Open job posting]({url})")
            meta = f"First seen: {row.get('first_seen')} · Last seen: {row.get('last_seen')}"
            if status == "applied":
                meta += f" · Applied: {row.get('applied_date') or 'N/A'}"
            st.caption(meta)

        def apply_status(_job_id: int, new_status: str):
            st.session_state.hidden_ids.add(_job_id)
            update_job_status(_job_id, new_status)
            st.session_state.db_version += 1
            st.rerun()

        with right:
            c1, c2, c3, c4 = st.columns(4, gap="small")
            with c1:
                st.markdown('<div class="btn-green">', unsafe_allow_html=True)
                b1 = st.button("⭐", key=f"int_{job_id}", use_container_width=True, disabled=(status == "interesting"))
                st.markdown("</div>", unsafe_allow_html=True)
            with c2:
                st.markdown('<div class="btn-red">', unsafe_allow_html=True)
                b2 = st.button("🚫", key=f"not_{job_id}", use_container_width=True, disabled=(status == "not_interesting"))
                st.markdown("</div>", unsafe_allow_html=True)
            with c3:
                st.markdown('<div class="btn-blue">', unsafe_allow_html=True)
                b3 = st.button("📨", key=f"applied_{job_id}", use_container_width=True, disabled=(status == "applied"))
                st.markdown("</div>", unsafe_allow_html=True)
            with c4:
                st.markdown('<div class="btn-gray">', unsafe_allow_html=True)
                b4 = st.button("🔁", key=f"new_{job_id}", use_container_width=True, disabled=(status == "new"))
                st.markdown("</div>", unsafe_allow_html=True)

            if b1:
                apply_status(job_id, "interesting")
            if b2:
                apply_status(job_id, "not_interesting")
            if b3:
                apply_status(job_id, "applied")
            if b4:
                apply_status(job_id, "new")

        text = row.get("snippet") or ""
        if text:
            container.write(text)
        container.divider()


# ---------- Jobindex view (batch triage, 30 per page) ----------

PAGE_SIZE = 30

def _sync_jobindex_selection(job_id: str):
    """Keep jobindex_selected_ids in sync with checkbox state (called from on_change)."""
    key = f"jix_cb_{job_id}"
    if st.session_state.get(key):
        st.session_state.jobindex_selected_ids.add(job_id)
    else:
        st.session_state.jobindex_selected_ids.discard(job_id)

def render_jobindex(container):
    """Show Jobindex jobs: filters in sidebar; compact list with company-interest toggle."""
    if not os.path.isfile(JOBINDEX_DB_PATH):
        container.info("No Jobindex database yet. Run the collection script first: python sandbox/jobindex_selenium/run_collection.py")
        return

    # Derive triage filter from View (New → pending, Interesting → interesting, Not → not_interesting, Applied → applied)
    view = st.session_state.get("active_view", "new")
    triage_filter = {"new": "pending", "interesting": "interesting", "not_interesting": "not_interesting", "applied": "applied"}.get(view, "pending")
    search_text = st.session_state.get("jobindex_search", "").strip()
    search_scope = st.session_state.get("jobindex_search_scope", "both")
    cluster_counts = get_jobindex_cluster_counts(top_n=15, db_path=JOBINDEX_DB_PATH)
    cluster_values: list[int | None] = [None] + [cid for cid, _, _ in cluster_counts]
    cluster_ix = st.session_state.get("jobindex_cluster_select", 0)
    if cluster_ix >= len(cluster_values):
        cluster_ix = 0
    selected_cluster_id = cluster_values[cluster_ix]

    if search_text or selected_cluster_id is not None:
        st.session_state.jobindex_page = 0

    page = st.session_state.jobindex_page
    offset = page * PAGE_SIZE
    search_param = search_text or None
    jobs = get_jobindex_jobs_list(
        limit=PAGE_SIZE,
        offset=offset,
        triage_status=triage_filter,
        search=search_param,
        search_scope=search_scope,
        cluster_id=selected_cluster_id,
        db_path=JOBINDEX_DB_PATH,
    )

    if not jobs:
        container.info("No jobs in this category or no matches for the search.")
        st.session_state.jobindex_page = 0
        return

    # Multi-select: batch Interesting / Not interesting (for pending or any view)
    selected = st.session_state.jobindex_selected_ids
    if triage_filter == "pending":
        btn_row = container.columns([2, 2, 4])
        with btn_row[0]:
            if st.button("🚫 Mark all on this page as not interesting", key="jobindex_batch_not"):
                n = update_jobindex_triage_batch([j["job_id"] for j in jobs], "not_interesting", JOBINDEX_DB_PATH)
                container.success(f"Marked {n} as not interesting.")
                st.rerun()
        with btn_row[1]:
            pass
    else:
        btn_row = container.columns(4)

    # Batch actions for selected (any triage view)
    sel_list = list(selected)
    if sel_list:
        container.caption(f"Selected: {len(sel_list)} job(s).")
        b1, b2, b3, _ = container.columns([1, 1, 1, 3])
        with b1:
            if st.button("⭐ Mark selected as Interesting", key="jix_batch_int"):
                n = update_jobindex_triage_batch(sel_list, "interesting", JOBINDEX_DB_PATH)
                st.session_state.jobindex_selected_ids = set()
                container.success(f"Marked {n} as interesting.")
                st.rerun()
        with b2:
            if st.button("🚫 Mark selected as Not interesting", key="jix_batch_not"):
                n = update_jobindex_triage_batch(sel_list, "not_interesting", JOBINDEX_DB_PATH)
                st.session_state.jobindex_selected_ids = set()
                container.success(f"Marked {n} as not interesting.")
                st.rerun()
        with b3:
            if st.button("Clear selection", key="jix_clear_sel"):
                st.session_state.jobindex_selected_ids = set()
                st.rerun()

    container.divider()
    interesting_companies = get_interesting_companies(JOBINDEX_DB_PATH)

    for j in jobs:
        job_id = j.get("job_id") or ""
        title = j.get("title") or "(no title)"
        company = (j.get("company") or "").strip()
        location = (j.get("location") or "").strip()
        url = j.get("url") or ""
        view_link = j.get("view_link") or url
        snippet = (j.get("snippet") or "").strip()
        full_desc = (j.get("full_description") or "").strip()
        description = (snippet + "\n\n" + full_desc).strip() or "—"
        is_company_interesting = company in interesting_companies

        col_cb, col_main, col_act = container.columns([1, 8, 3], vertical_alignment="center")
        with col_cb:
            st.checkbox(
                "Select",
                value=(job_id in selected),
                key=f"jix_cb_{job_id}",
                on_change=_sync_jobindex_selection,
                args=(job_id,),
                label_visibility="collapsed",
            )
        with col_main:
            company_display = f" **·** {company}" if company else ""
            loc_display = f" **·** {location}" if location else ""
            st.markdown(f"**{title}**{company_display}{loc_display} [Open]({view_link})")
            with st.expander("Description", expanded=False):
                st.caption(description[:2000] if len(description) > 2000 else description)
        with col_act:
            if triage_filter == "pending":
                c1, c2, c3 = st.columns(3, gap="small")
                with c1:
                    if st.button("⭐", key=f"jix_int_{job_id}", use_container_width=True, help="Job interesting"):
                        update_jobindex_triage_one(job_id, "interesting", JOBINDEX_DB_PATH)
                        st.rerun()
                with c2:
                    if st.button("🚫", key=f"jix_not_{job_id}", use_container_width=True, help="Not interesting"):
                        update_jobindex_triage_one(job_id, "not_interesting", JOBINDEX_DB_PATH)
                        st.rerun()
                with c3:
                    if company:
                        if is_company_interesting:
                            if st.button("★", key=f"jix_co_{job_id}", use_container_width=True, help="Company interesting (click to remove)"):
                                remove_interesting_company(company, JOBINDEX_DB_PATH)
                                st.rerun()
                        else:
                            if st.button("☆", key=f"jix_co_{job_id}", use_container_width=True, help="Mark company interesting"):
                                add_interesting_company(company, JOBINDEX_DB_PATH)
                                st.rerun()
            elif triage_filter == "interesting":
                c1, c2 = st.columns(2, gap="small")
                with c1:
                    if st.button("🚫", key=f"jix_not_{job_id}", use_container_width=True, help="Move to not interesting"):
                        update_jobindex_triage_one(job_id, "not_interesting", JOBINDEX_DB_PATH)
                        st.rerun()
                with c2:
                    if st.button("📨", key=f"jix_app_{job_id}", use_container_width=True, help="Mark as applied"):
                        update_jobindex_triage_one(job_id, "applied", JOBINDEX_DB_PATH)
                        st.rerun()
                if company and is_company_interesting:
                    st.caption("★ Company")
            elif triage_filter == "not_interesting":
                if st.button("⭐", key=f"jix_int_{job_id}", use_container_width=True, help="Move to interesting"):
                    update_jobindex_triage_one(job_id, "interesting", JOBINDEX_DB_PATH)
                    st.rerun()
                if company and is_company_interesting:
                    st.caption("★ Company")
            elif triage_filter == "applied":
                c1, c2 = st.columns(2, gap="small")
                with c1:
                    if st.button("⭐", key=f"jix_int_{job_id}", use_container_width=True, help="Move to interesting"):
                        update_jobindex_triage_one(job_id, "interesting", JOBINDEX_DB_PATH)
                        st.rerun()
                with c2:
                    if st.button("🚫", key=f"jix_not_{job_id}", use_container_width=True, help="Move to not interesting"):
                        update_jobindex_triage_one(job_id, "not_interesting", JOBINDEX_DB_PATH)
                        st.rerun()
                if company and is_company_interesting:
                    st.caption("★ Company")
            else:
                if company and is_company_interesting:
                    st.caption("★ Company")
        container.divider()

    # Pagination
    prev_col, next_col, _ = container.columns([1, 1, 4])
    with prev_col:
        if st.button("⬅ Previous page", key="jix_prev", disabled=(page == 0)):
            st.session_state.jobindex_page = max(0, page - 1)
            st.rerun()
    with next_col:
        if st.button("Next page ➡", key="jix_next", disabled=(len(jobs) < PAGE_SIZE)):
            st.session_state.jobindex_page = page + 1
            st.rerun()


def render_interesting_all(container):
    """Show all interesting jobs in one view: it-jobbank first, then Jobindex."""
    limit = st.session_state.get("filter_limit", 50)

    container.markdown("### From it-jobbank")
    render_jobs_table("interesting", container, None, None, limit)

    container.markdown("### From Jobindex")
    if not os.path.isfile(JOBINDEX_DB_PATH):
        container.caption("No Jobindex data. Run the Jobindex collection from Scrapers.")
        return
    jobs = get_jobindex_jobs_list(
        limit=500,
        offset=0,
        triage_status="interesting",
        db_path=JOBINDEX_DB_PATH,
    )
    if not jobs:
        container.info("No interesting Jobindex jobs.")
        return
    container.caption(f"Showing {len(jobs)} Jobindex job(s)")
    interesting_companies = get_interesting_companies(JOBINDEX_DB_PATH)
    for j in jobs:
        job_id = j.get("job_id") or ""
        title = j.get("title") or "(no title)"
        company = (j.get("company") or "").strip()
        location = (j.get("location") or "").strip()
        view_link = j.get("view_link") or j.get("url") or ""
        snippet = (j.get("snippet") or "").strip()
        full_desc = (j.get("full_description") or "").strip()
        description = (snippet + "\n\n" + full_desc).strip() or "—"
        is_company_interesting = company in interesting_companies
        col_main, col_act = container.columns([8, 3], vertical_alignment="center")
        with col_main:
            company_display = f" **·** {company}" if company else ""
            loc_display = f" **·** {location}" if location else ""
            st.markdown(f"**{title}**{company_display}{loc_display} [Open]({view_link})")
            with st.expander("Description", expanded=False):
                st.caption(description[:2000] if len(description) > 2000 else description)
        with col_act:
            c1, c2 = st.columns(2, gap="small")
            with c1:
                if st.button("🚫", key=f"jix_all_not_{job_id}", use_container_width=True, help="Move to not interesting"):
                    update_jobindex_triage_one(job_id, "not_interesting", JOBINDEX_DB_PATH)
                    st.rerun()
            with c2:
                if st.button("📨", key=f"jix_all_app_{job_id}", use_container_width=True, help="Mark as applied"):
                    update_jobindex_triage_one(job_id, "applied", JOBINDEX_DB_PATH)
                    st.rerun()
            if company and is_company_interesting:
                st.caption("★ Company")
        container.divider()


# ---------- Scraper control panel view ----------

def _run_jobindex_collection(areas: int, max_pages: int | None, backend: str, root: Path) -> tuple[int, str]:
    """Run jobindex run_collection.py in subprocess. Returns (returncode, combined stdout+stderr)."""
    import subprocess
    import sys
    script = root / "sandbox" / "jobindex_selenium" / "run_collection.py"
    if not script.exists():
        return -1, f"Script not found: {script}"
    args = [sys.executable, str(script), "--backend", backend]
    if areas > 0:
        args.extend(["--areas", str(areas)])
    if max_pages is not None and max_pages > 0:
        args.extend(["--max-pages", str(max_pages)])
    try:
        result = subprocess.run(
            args,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=3600,
        )
        out = (result.stdout or "") + (result.stderr or "")
        return result.returncode, out
    except subprocess.TimeoutExpired:
        return -1, "Run timed out (1 hour)."
    except Exception as e:
        return -1, str(e)


def _run_jobindex_collection_streaming(
    areas: int,
    max_pages: int | None,
    backend: str,
    root: Path,
    log_placeholder,
    status_placeholder,
) -> tuple[int, str]:
    """Run jobindex run_collection.py and stream stdout/stderr into log_placeholder in real time."""
    import subprocess
    import sys
    script = root / "sandbox" / "jobindex_selenium" / "run_collection.py"
    if not script.exists():
        return -1, f"Script not found: {script}"
    # -u: unbuffered so we see each print() immediately
    args = [sys.executable, "-u", str(script), "--backend", backend]
    if areas > 0:
        args.extend(["--areas", str(areas)])
    if max_pages is not None and max_pages > 0:
        args.extend(["--max-pages", str(max_pages)])
    lines: List[str] = []
    try:
        proc = subprocess.Popen(
            args,
            cwd=str(root),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        assert proc.stdout is not None
        while True:
            line = proc.stdout.readline()
            if line:
                lines.append(line.rstrip("\n"))
                log_placeholder.code("\n".join(lines))
                # Optionally refresh status with last line (e.g. "Area 3/25")
                if line.strip().startswith("Area "):
                    status_placeholder.info(f"Jobindex running… {line.strip()}")
            if proc.poll() is not None:
                break
        remaining = proc.stdout.read()
        if remaining:
            for line in remaining.splitlines():
                lines.append(line)
            log_placeholder.code("\n".join(lines))
        out = "\n".join(lines)
        return (proc.returncode or -1), out
    except Exception as e:
        lines.append(str(e))
        log_placeholder.code("\n".join(lines))
        return -1, "\n".join(lines)


def render_scrapers(container):
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parent

    container.subheader("Scrapers")

    scraper_options = ["it_jobbank", "jobindex"]
    selected_key = container.selectbox(
        "Choose scraper",
        options=scraper_options,
        format_func=lambda k: SCRAPERS[k].label if k in SCRAPERS else "Jobindex (CPH areas)",
        key="scraper_selected",
    )

    status_box = container.empty()
    prog = container.progress(0)
    current_url = container.empty()
    log_box = container.empty()

    def push_log(lines: List[str], msg: str, keep: int = 50) -> List[str]:
        lines.append(msg)
        if len(lines) > keep:
            lines = lines[-keep:]
        return lines

    # ----- it-jobbank: settings (no sitemap URL), Quick status, Run -----
    if selected_key == "it_jobbank":
        spec = SCRAPERS["it_jobbank"]
        sitemap_url = spec.default_sitemap_url  # fixed, no input

        p1, p2, p3 = container.columns(3)
        with p1:
            max_sitemaps = st.number_input(
                "Max sitemaps (0 = all)",
                min_value=0,
                max_value=100000,
                value=0,
                step=1,
                key="it_jobbank_max_sitemaps",
            )
        with p2:
            limit = st.number_input(
                "Job limit (0 = no limit)",
                min_value=0,
                max_value=1000000,
                value=0,
                step=10,
                key="it_jobbank_limit",
            )
        with p3:
            timeout = st.number_input(
                "Request timeout (sec)",
                min_value=1,
                max_value=120,
                value=10,
                step=1,
                key="it_jobbank_timeout",
            )
        delay = container.slider(
            "Delay range between requests (sec)",
            min_value=0.0,
            max_value=5.0,
            value=(0.25, 0.75),
            step=0.05,
            key="it_jobbank_delay",
        )
        delay_range: Tuple[float, float] = (float(delay[0]), float(delay[1]))
        max_sitemaps_opt: Optional[int] = None if int(max_sitemaps) == 0 else int(max_sitemaps)
        limit_opt: Optional[int] = None if int(limit) == 0 else int(limit)

        b1, b2, b3, b4 = container.columns([1, 1, 1, 2])
        with b1:
            status_clicked = st.button("🔎 Quick status", use_container_width=True, key="scraper_status")
        with b2:
            run_clicked = st.button("▶ Run it-jobbank", use_container_width=True, key="scraper_run")
        with b3:
            run_all_clicked = st.button("▶ Run all (it-jobbank → Jobindex)", use_container_width=True, key="scraper_run_all")
        with b4:
            stop_clicked = st.button("⛔ Stop", use_container_width=True, key="scraper_stop_btn")

        if stop_clicked:
            st.session_state.scraper_stop = True
            container.warning("Stop requested. Scraper will stop after the current URL.")
            return

        if status_clicked:
            st.session_state.scraper_stop = False
            logs: List[str] = []
            logs = push_log(logs, f"[STATUS] Using {spec.label}")
            log_box.code("\n".join(logs))
            db = JobDatabase(DB_PATH)
            scraper = spec.cls(sitemap_url, timeout=int(timeout), delay_range=delay_range)
            status_box.info("Fetching URLs from sitemap(s)...")
            try:
                all_urls = list(scraper.iter_urls(max_sitemaps=max_sitemaps_opt))
            except Exception as e:
                status_box.error(f"Failed: {e}")
                return
            total_urls = len(all_urls)
            new_urls = db.filter_new_urls(all_urls, scraper.SOURCE_NAME)
            status_box.success(f"Total: {total_urls} • New: {len(new_urls)} • In DB: {total_urls - len(new_urls)}")
            st.session_state.scraper_last_status = {"scraper": spec.label, "total_urls": total_urls, "new_urls": len(new_urls)}
            return

        if run_clicked or run_all_clicked:
            st.session_state.scraper_stop = False
            logs: List[str] = []
            logs = push_log(logs, f"[RUN] Starting {spec.label}")
            log_box.code("\n".join(logs))
            db = JobDatabase(DB_PATH)
            scraper = spec.cls(sitemap_url, timeout=int(timeout), delay_range=delay_range)
            status_box.info("Step 1/3: Fetching URLs from sitemap(s)...")
            prog.progress(0)
            try:
                all_urls = list(scraper.iter_urls(max_sitemaps=max_sitemaps_opt))
            except Exception as e:
                status_box.error(f"Failed: {e}")
                return
            total_urls = len(all_urls)
            logs = push_log(logs, f"[INFO] Found {total_urls} job URLs")
            log_box.code("\n".join(logs))
            status_box.info("Step 2/3: Filtering new URLs...")
            new_urls = db.filter_new_urls(all_urls, scraper.SOURCE_NAME)
            logs = push_log(logs, f"[INFO] New: {len(new_urls)}")
            log_box.code("\n".join(logs))
            if not new_urls:
                status_box.success("No new jobs to scrape.")
                prog.progress(100)
                if run_all_clicked:
                    status_box.info("Running Jobindex collection next...")
                    logs = push_log(logs, "[RUN] Starting Jobindex (run_collection.py)")
                    log_box.code("\n".join(logs))
                    code, out = _run_jobindex_collection_streaming(
                        st.session_state.get("jobindex_areas", 0),
                        st.session_state.get("jobindex_max_pages") or None,
                        st.session_state.get("jobindex_backend", "selenium"),
                        root,
                        log_box,
                        status_box,
                    )
                    logs = push_log(logs, f"[Jobindex] returncode={code}")
                    logs = push_log(logs, out[-2000:] if len(out) > 2000 else out)
                    log_box.code("\n".join(logs))
                return
            status_box.info("Step 3/3: Scraping + saving...")
            to_process = new_urls[:limit_opt] if limit_opt else new_urls
            total = len(to_process)
            processed = saved = errors = 0
            for idx, url in enumerate(to_process, start=1):
                if st.session_state.scraper_stop:
                    logs = push_log(logs, "[STOP] Stopped.")
                    log_box.code("\n".join(logs))
                    status_box.warning(f"Stopped. Saved {saved}. Errors {errors}.")
                    return
                current_url.markdown(f"**Current:** {url}")
                try:
                    job = scraper.parse_job(url)
                    db.save_job(job)
                    saved += 1
                except Exception as e:
                    errors += 1
                    logs = push_log(logs, f"[ERROR] {e}")
                processed += 1
                prog.progress(int((processed / total) * 100))
                status_box.info(f"Processed {processed}/{total} • Saved {saved} • Errors {errors}")
                if idx % 5 == 0 or errors > 0:
                    log_box.code("\n".join(logs))
            current_url.empty()
            prog.progress(100)
            status_box.success(f"it-jobbank done. Saved {saved}. Errors {errors}.")
            st.session_state.db_version += 1
            if run_all_clicked:
                status_box.info("Running Jobindex collection...")
                logs = push_log(logs, "[RUN] Starting Jobindex (run_collection.py)")
                log_box.code("\n".join(logs))
                code, out = _run_jobindex_collection_streaming(
                    st.session_state.get("jobindex_areas", 0),
                    st.session_state.get("jobindex_max_pages") or None,
                    st.session_state.get("jobindex_backend", "selenium"),
                    root,
                    log_box,
                    status_box,
                )
                logs = push_log(logs, f"[Jobindex] returncode={code}")
                logs = push_log(logs, out[-3000:] if len(out) > 3000 else out)
                log_box.code("\n".join(logs))
                status_box.success("Run all finished." if code == 0 else f"Jobindex exited with code {code}.")
            return

        snap = st.session_state.scraper_last_status
        if snap:
            container.caption(f"Last: {snap['scraper']} • total={snap['total_urls']} • new={snap['new_urls']}")
        return

    # ----- Jobindex: settings + Run (subprocess) -----
    container.caption("Jobindex: CPH areas, Selenium or Playwright. Run from app or terminal.")
    j1, j2, j3 = container.columns(3)
    with j1:
        jobindex_areas = st.number_input(
            "Max areas (0 = all CPH)",
            min_value=0,
            max_value=100,
            value=0,
            step=1,
            key="jobindex_areas",
        )
    with j2:
        jobindex_max_pages = st.number_input(
            "Max pages per area (0 = all)",
            min_value=0,
            max_value=100,
            value=0,
            step=1,
            key="jobindex_max_pages",
        )
    with j3:
        jobindex_backend = st.radio(
            "Backend",
            options=["selenium", "playwright"],
            key="jobindex_backend",
            horizontal=True,
        )
    b1, b2, _ = container.columns([1, 1, 2])
    with b1:
        run_jix_clicked = st.button("▶ Run Jobindex", use_container_width=True, key="run_jobindex")
    with b2:
        run_all_jix_clicked = st.button("▶ Run all (it-jobbank → Jobindex)", use_container_width=True, key="scraper_run_all_jix")

    if run_jix_clicked:
        status_box.info("Running Jobindex collection (this may take several minutes)...")
        log_box.code("")
        code, out = _run_jobindex_collection_streaming(
            jobindex_areas if jobindex_areas > 0 else 0,
            jobindex_max_pages if jobindex_max_pages > 0 else None,
            jobindex_backend,
            root,
            log_box,
            status_box,
        )
        status_box.success("Jobindex run finished." if code == 0 else f"Exited with code {code}.")
        snap = get_jobindex_last_run_summary(JOBINDEX_DB_PATH)
        if snap:
            finished = snap.get("finished_at") or snap.get("started_at") or ""
            container.caption(
                f"Last Jobindex run: areas={snap['areas_visited']}, pages={snap['pages_fetched']}, "
                f"new={snap['jobs_inserted']}, updated={snap['jobs_updated']} • finished {finished}"
            )
        return

    if run_all_jix_clicked:
        status_box.info("Run all: it-jobbank first, then Jobindex...")
        logs = []
        spec = SCRAPERS["it_jobbank"]
        sitemap_url = spec.default_sitemap_url
        delay = st.session_state.get("it_jobbank_delay", (0.25, 0.75))
        delay_range = (float(delay[0]), float(delay[1]))
        max_sitemaps = st.session_state.get("it_jobbank_max_sitemaps", 0)
        limit = st.session_state.get("it_jobbank_limit", 0)
        timeout = st.session_state.get("it_jobbank_timeout", 10)
        max_sitemaps_opt = None if max_sitemaps == 0 else max_sitemaps
        limit_opt = None if limit == 0 else int(limit)
        db = JobDatabase(DB_PATH)
        scraper = spec.cls(sitemap_url, timeout=int(timeout), delay_range=delay_range)
        prog.progress(0)
        try:
            all_urls = list(scraper.iter_urls(max_sitemaps=max_sitemaps_opt))
        except Exception as e:
            status_box.error(str(e))
            return
        new_urls = db.filter_new_urls(all_urls, scraper.SOURCE_NAME)
        to_process = new_urls[:limit_opt] if limit_opt else new_urls
        total = len(to_process)
        processed = saved = errors = 0
        for idx, url in enumerate(to_process, start=1):
            current_url.markdown(f"**Current:** {url}")
            try:
                job = scraper.parse_job(url)
                db.save_job(job)
                saved += 1
            except Exception as e:
                errors += 1
                logs = push_log(logs, f"[ERROR] {e}")
            processed += 1
            prog.progress(int((processed / total) * 50))  # first half for it-jobbank
            if idx % 5 == 0:
                logs = push_log(logs, f"it-jobbank: {processed}/{total} saved={saved}")
                log_box.code("\n".join(logs))
        st.session_state.db_version += 1
        status_box.info("it-jobbank done. Running Jobindex...")
        prog.progress(50)
        code, out = _run_jobindex_collection_streaming(
            jobindex_areas if jobindex_areas > 0 else 0,
            jobindex_max_pages if jobindex_max_pages > 0 else None,
            jobindex_backend,
            root,
            log_box,
            status_box,
        )
        logs = push_log(logs, f"[Jobindex] returncode={code}")
        logs = push_log(logs, out[-3000:] if len(out) > 3000 else out)
        log_box.code("\n".join(logs))
        prog.progress(100)
        status_box.success("Run all finished." if code == 0 else f"Jobindex exited with code {code}.")
        return

    # Always show last it-jobbank quick-status (if any)
    snap = st.session_state.scraper_last_status
    if snap:
        container.caption(f"Last it-jobbank status: {snap['scraper']} • total={snap['total_urls']} • new={snap['new_urls']}")

    # Always show last Jobindex run summary (if any)
    jix = get_jobindex_last_run_summary(JOBINDEX_DB_PATH)
    if jix:
        finished = jix.get("finished_at") or jix.get("started_at") or ""
        container.caption(
            f"Last Jobindex run: areas={jix['areas_visited']}, pages={jix['pages_fetched']}, "
            f"new={jix['jobs_inserted']}, updated={jix['jobs_updated']} • finished {finished}"
        )

def _watchlist_save():
    name = st.session_state.get("wl_name", "").strip()
    url = st.session_state.get("wl_url", "").strip()
    notes = st.session_state.get("wl_notes", "")

    add_watch_item(name, url, notes)

    # clear inputs safely
    st.session_state["wl_name"] = ""
    st.session_state["wl_url"] = ""
    st.session_state["wl_notes"] = ""


def _wl_save_cb():
    add_watch_item(st.session_state.get("wl_name", ""), st.session_state.get("wl_url", ""))
    # IKKE sett wl_name/wl_url her (Streamlit blir sur hvis widget allerede er instansiert)
    # Vi bruker heller en rerun + default_value via session reset flag.
    st.session_state["_wl_clear_inputs"] = True
    st.rerun()

def render_watchlist(container):
    container.subheader("Company watchlist")

    # Clear inputs på en Streamlit-safe måte:
    if st.session_state.get("_wl_clear_inputs"):
        # Fjern keys helt før widgets instansieres
        st.session_state.pop("wl_name", None)
        st.session_state.pop("wl_url", None)
        st.session_state["_wl_clear_inputs"] = False

    # Add row (minimal)
    a, b, c = container.columns([2, 6, 1])
    with a:
        st.text_input("Name", key="wl_name", label_visibility="collapsed", placeholder="Company")
    with b:
        st.text_input("URL", key="wl_url", label_visibility="collapsed", placeholder="https://...")
    with c:
        st.button("Save", use_container_width=True, on_click=_wl_save_cb)

    # Optional: run all scrapers to refresh new jobs
    if container.button("🔍 Check watchlist now"):
        result = run_watchlist_check()
        container.success(f"Checked {result['companies']} companies (fetched {result['jobs']} jobs).")
        st.rerun()

    rows = get_watchlist_rows()
    if not rows:
        container.info("No companies yet.")
        return

    container.divider()

    # Header: 3 kolonner
    h1, h2, h3 = container.columns([4, 2, 4])
    h1.markdown("**Name**")
    h2.markdown("**Last visited**")
    h3.markdown("**New jobs**")
    container.divider()

    # Hvis vi nettopp trykket på et navn, åpne URL via JS i starten av render
    pending = st.session_state.get("_wl_open_url")
    if pending:
        js_open_new_tab(pending)
        st.session_state["_wl_open_url"] = None

    for r in rows:
        item_id = int(r["id"])
        name = r["name"] or ""
        url = r["url"] or ""
        last = r["last_clicked"] or "—"

        new_count, new_rows = get_watchlist_new_jobs(item_id, limit=8)

        c1, c2, c3 = container.columns([4, 2, 4], vertical_alignment="top")

        with c1:
            label = f"{name} ({new_count} new)" if new_count else name
            # Klikk navn -> oppdater DB + sett pending url + rerun
            if st.button(label, key=f"wl_open_{item_id}", use_container_width=True):
                mark_watch_clicked(item_id)
                st.session_state["_wl_open_url"] = url
                st.rerun()

        with c2:
            st.write(last)

        with c3:
            if new_rows:
                for j in new_rows:
                    title = j.get("title") or "(no title)"
                    link = j.get("url") or url
                    st.markdown(f"- [{title}]({link})")
                if new_count > len(new_rows):
                    st.caption(f"... and {new_count - len(new_rows)} more.")




# ---------- MAIN RENDER ----------

# No longer in sidebar: source and search removed; use None. Limit from slider.
selected_source = None
search_text = None
limit = st.session_state.get("filter_limit", 50)

view = st.session_state.active_view
platform = st.session_state.get("platform", "main")

# Interesting: single consolidated view (it-jobbank + Jobindex)
if view == "interesting":
    st.subheader("Interesting jobs (all sources)")
    render_interesting_all(st)
elif platform == "main":
    if view == "focus":
        render_focus(st, selected_source, search_text, st.session_state.focus_limit)
    elif view == "new":
        st.subheader("New jobs")
        render_jobs_table("new", st, selected_source, search_text, limit)
    elif view == "not_interesting":
        st.subheader("Not interesting jobs")
        render_jobs_table("not_interesting", st, selected_source, search_text, limit)
    elif view == "applied":
        st.subheader("Applied")
        render_jobs_table("applied", st, selected_source, search_text, limit)
    elif view == "scrapers":
        render_scrapers(st)
    elif view == "watchlist":
        render_watchlist(st)
    else:
        st.error(f"Unknown view: {view}")
else:
    # Platform: Jobindex (triage filter is derived from active_view in render_jobindex)
    if view == "focus":
        st.caption("Triage Jobindex: use the list below (pending).")
        render_jobindex(st)
    elif view == "new":
        st.subheader("Jobindex — Pending")
        render_jobindex(st)
    elif view == "not_interesting":
        st.subheader("Jobindex — Not interesting")
        render_jobindex(st)
    elif view == "applied":
        st.subheader("Jobindex — Applied")
        render_jobindex(st)
    elif view == "scrapers":
        render_scrapers(st)
    elif view == "watchlist":
        render_watchlist(st)
    else:
        st.error(f"Unknown view: {view}")
