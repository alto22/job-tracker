import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from typing import Optional, Type, Dict, List, Tuple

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
    conn = get_connection()
    with closing(conn.cursor()) as cur:
        cur.execute("""
        CREATE TABLE IF NOT EXISTS watchlist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            url TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_clicked TEXT
        );
        """)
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
        cur.execute("SELECT id, name, url, last_clicked FROM watchlist")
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

# Jobindex view state (pagination)
if "jobindex_page" not in st.session_state:
    st.session_state.jobindex_page = 0
if "jobindex_triage_filter" not in st.session_state:
    st.session_state.jobindex_triage_filter = "pending"

# Scraper state
if "scraper_selected" not in st.session_state:
    st.session_state.scraper_selected = "it_jobbank"
if "scraper_stop" not in st.session_state:
    st.session_state.scraper_stop = False
if "scraper_last_status" not in st.session_state:
    st.session_state.scraper_last_status = None  # dict snapshot


# ---------- Sidebar (filters + view + overview) ----------

with st.sidebar:
    st.header("Filters")

    counts = get_status_counts_cached(st.session_state.db_version)
    st.subheader("Overview")
    st.metric("Total", counts["total"])
    c1, c2 = st.columns(2)
    with c1:
        st.metric("New", counts["new"])
        st.metric("Not", counts["not_interesting"])
    with c2:
        st.metric("Interesting", counts["interesting"])
        st.metric("Applied", counts["applied"])

    st.divider()

    sources = get_sources_cached()
    selected_source = st.selectbox("Source", options=["(all)"] + sources, key="filter_source")
    if selected_source == "(all)":
        selected_source = None

    search_text = st.text_input("Search (title/company/location/snippet)", key="filter_search")

    limit = st.slider(
        "Antall jobber per side",
        min_value=20,
        max_value=300,
        value=50,
        step=10,
        key="filter_limit",
    )

    st.divider()
    st.subheader("View")
    view_labels = {
        "focus": "🎯 Focus (1-by-1)",
        "new": "🆕 New",
        "interesting": "⭐ Interesting",
        "not_interesting": "🙅 Not interesting",
        "applied": "📨 Applied",
        "jobindex": "📋 Jobindex (batch triage)",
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

def render_jobindex(container):
    """Show Jobindex jobs from jobindex_jobs.db: 30 per page, batch 'Mark all not interesting'."""
    if not os.path.isfile(JOBINDEX_DB_PATH):
        container.info("No Jobindex database yet. Run the collection script first: python sandbox/jobindex_selenium/run_collection.py")
        return

    counts = get_jobindex_counts(JOBINDEX_DB_PATH)
    container.caption(f"Total: {counts['total']} | Pending: {counts['pending']} | Interesting: {counts['interesting']} | Not: {counts['not_interesting']}")

    triage_filter = container.radio(
        "Show",
        options=["pending", "interesting", "not_interesting"],
        format_func=lambda x: {"pending": "Pending", "interesting": "Interesting", "not_interesting": "Not interesting"}[x],
        key="jobindex_triage_filter",
        horizontal=True,
    )
    page = st.session_state.jobindex_page
    offset = page * PAGE_SIZE
    jobs = get_jobindex_jobs_list(
        limit=PAGE_SIZE,
        offset=offset,
        triage_status=triage_filter,
        db_path=JOBINDEX_DB_PATH,
    )

    if not jobs:
        container.info("No jobs in this category.")
        st.session_state.jobindex_page = 0
        return

    # Batch: mark all on this page as not interesting (only when viewing pending)
    if triage_filter == "pending":
        job_ids_page = [j["job_id"] for j in jobs]
        if container.button("🚫 Mark all on this page as not interesting", key="jobindex_batch_not"):
            n = update_jobindex_triage_batch(job_ids_page, "not_interesting", JOBINDEX_DB_PATH)
            container.success(f"Marked {n} as not interesting.")
            st.rerun()

    container.divider()

    for j in jobs:
        job_id = j.get("job_id") or ""
        title = j.get("title") or "(no title)"
        company = j.get("company") or ""
        location = j.get("location") or ""
        url = j.get("url") or ""
        snippet = (j.get("snippet") or "")[:300]
        left, right = container.columns([8, 4], vertical_alignment="top")
        with left:
            st.markdown(f"**{title}**")
            st.markdown(f"{company} · {location}")
            st.markdown(f"[Open job]({url})")
            if snippet:
                st.caption(snippet)
        with right:
            if triage_filter == "pending":
                c1, c2 = st.columns(2, gap="small")
                with c1:
                    if st.button("⭐", key=f"jix_int_{job_id}", use_container_width=True):
                        update_jobindex_triage_one(job_id, "interesting", JOBINDEX_DB_PATH)
                        st.rerun()
                with c2:
                    if st.button("🚫", key=f"jix_not_{job_id}", use_container_width=True):
                        update_jobindex_triage_one(job_id, "not_interesting", JOBINDEX_DB_PATH)
                        st.rerun()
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


# ---------- Scraper control panel view ----------

def render_scrapers(container):
    container.subheader("Scrapers")

    # Select scraper
    scraper_keys = list(SCRAPERS.keys())
    def fmt(k: str) -> str:
        return SCRAPERS[k].label

    selected_key = container.selectbox(
        "Choose scraper",
        options=scraper_keys,
        format_func=fmt,
        key="scraper_selected",
    )
    spec = SCRAPERS[selected_key]

    # Parameters (per-scraper, stored in session_state keys)
    sitemap_url = container.text_input(
        "Sitemap URL",
        value=spec.default_sitemap_url,
        key=f"{selected_key}_sitemap_url",
    )

    p1, p2, p3 = container.columns(3)
    with p1:
        max_sitemaps = st.number_input(
            "Max sitemaps (0 = all)",
            min_value=0,
            max_value=100000,
            value=0,
            step=1,
            key=f"{selected_key}_max_sitemaps",
        )
    with p2:
        limit = st.number_input(
            "Job limit (0 = no limit)",
            min_value=0,
            max_value=1000000,
            value=0,
            step=10,
            key=f"{selected_key}_limit",
        )
    with p3:
        timeout = st.number_input(
            "Request timeout (sec)",
            min_value=1,
            max_value=120,
            value=10,
            step=1,
            key=f"{selected_key}_timeout",
        )

    delay = container.slider(
        "Delay range between requests (sec)",
        min_value=0.0,
        max_value=5.0,
        value=(0.25, 0.75),
        step=0.05,
        key=f"{selected_key}_delay",
    )
    delay_range: Tuple[float, float] = (float(delay[0]), float(delay[1]))

    max_sitemaps_opt: Optional[int] = None if int(max_sitemaps) == 0 else int(max_sitemaps)
    limit_opt: Optional[int] = None if int(limit) == 0 else int(limit)

    # Status snapshot area
    status_box = container.empty()
    prog = container.progress(0)
    current_url = container.empty()
    log_box = container.empty()

    def push_log(lines: List[str], msg: str, keep: int = 50) -> List[str]:
        lines.append(msg)
        if len(lines) > keep:
            lines = lines[-keep:]
        return lines

    # Buttons row
    b1, b2, b3 = container.columns([1, 1, 2])
    with b1:
        status_clicked = st.button("🔎 Quick status", use_container_width=True)
    with b2:
        run_clicked = st.button("▶ Run scraper", use_container_width=True)
    with b3:
        stop_clicked = st.button("⛔ Stop", use_container_width=True)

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

        # Fetch URLs
        status_box.info("Fetching URLs from sitemap(s)...")
        try:
            all_urls = list(scraper.iter_urls(max_sitemaps=max_sitemaps_opt))
        except Exception as e:
            status_box.error(f"Failed to read sitemap(s): {e}")
            return

        total_urls = len(all_urls)
        status_box.info(f"Found {total_urls} job URLs in sitemap(s). Filtering new URLs...")
        new_urls = db.filter_new_urls(all_urls, scraper.SOURCE_NAME)
        status_box.success(
            f"Total URLs: {total_urls} • New URLs: {len(new_urls)} • Already in DB: {total_urls - len(new_urls)}"
        )

        # store snapshot
        st.session_state.scraper_last_status = {
            "scraper": spec.label,
            "total_urls": total_urls,
            "new_urls": len(new_urls),
        }
        return

    if run_clicked:
        st.session_state.scraper_stop = False
        logs: List[str] = []
        logs = push_log(logs, f"[RUN] Starting {spec.label}")
        log_box.code("\n".join(logs))

        db = JobDatabase(DB_PATH)
        scraper = spec.cls(sitemap_url, timeout=int(timeout), delay_range=delay_range)

        # Step 1: read urls
        status_box.info("Step 1/3: Fetching URLs from sitemap(s)...")
        prog.progress(0)

        try:
            all_urls = list(scraper.iter_urls(max_sitemaps=max_sitemaps_opt))
        except Exception as e:
            status_box.error(f"Failed to read sitemap(s): {e}")
            return

        total_urls = len(all_urls)
        logs = push_log(logs, f"[INFO] Found {total_urls} total job URLs from sitemap(s)")
        log_box.code("\n".join(logs))

        # Step 2: filter
        status_box.info("Step 2/3: Filtering new URLs against database...")
        new_urls = db.filter_new_urls(all_urls, scraper.SOURCE_NAME)
        logs = push_log(logs, f"[INFO] New URLs: {len(new_urls)} (skipping {total_urls - len(new_urls)})")
        log_box.code("\n".join(logs))

        if not new_urls:
            status_box.success("No new jobs to scrape.")
            prog.progress(100)
            return

        # Step 3: scrape + save (live)
        status_box.info("Step 3/3: Scraping + saving (live progress)...")

        to_process = new_urls if limit_opt is None else new_urls[:limit_opt]
        total = len(to_process)

        processed = 0
        saved = 0
        errors = 0

        for idx, url in enumerate(to_process, start=1):
            if st.session_state.scraper_stop:
                logs = push_log(logs, "[STOP] Stopped by user.")
                log_box.code("\n".join(logs))
                status_box.warning(f"Stopped. Processed {processed}/{total}. Saved {saved}. Errors {errors}.")
                return

            current_url.markdown(f"**Current:** {url}")

            try:
                job = scraper.parse_job(url)
                db.save_job(job)  # save immediately for best feedback
                saved += 1
            except Exception as e:
                errors += 1
                logs = push_log(logs, f"[ERROR] {url} -> {e}")

            processed += 1
            pct = int((processed / total) * 100)
            prog.progress(pct)

            # lightweight UI updates
            status_box.info(
                f"Processed {processed}/{total} • Saved {saved} • Errors {errors}"
            )
            if idx % 5 == 0 or errors > 0:
                log_box.code("\n".join(logs))

        # Finish
        current_url.empty()
        prog.progress(100)
        status_box.success(f"Done. Processed {processed}/{total} • Saved {saved} • Errors {errors}")

        # bump version so overview & job lists refresh
        st.session_state.db_version += 1
        return

    # If no button pressed, show last quick-status snapshot if available
    snap = st.session_state.scraper_last_status
    if snap:
        container.caption(f"Last status: {snap['scraper']} • total_urls={snap['total_urls']} • new_urls={snap['new_urls']}")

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

    rows = get_watchlist_rows()
    if not rows:
        container.info("No companies yet.")
        return

    container.divider()

    # Header: 2 kolonner
    h1, h2 = container.columns([4, 2])
    h1.markdown("**Name**")
    h2.markdown("**Last visited**")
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

        c1, c2 = container.columns([4, 2], vertical_alignment="center")

        with c1:
            # Klikk navn -> oppdater DB + sett pending url + rerun
            if st.button(name, key=f"wl_open_{item_id}", use_container_width=True):
                mark_watch_clicked(item_id)
                st.session_state["_wl_open_url"] = url
                st.rerun()

        with c2:
            st.write(last)




# ---------- MAIN RENDER ----------

view = st.session_state.active_view

if view == "focus":
    render_focus(st, selected_source, search_text, st.session_state.focus_limit)
elif view == "new":
    st.subheader("New jobs")
    render_jobs_table("new", st, selected_source, search_text, limit)
elif view == "interesting":
    st.subheader("Interesting jobs")
    render_jobs_table("interesting", st, selected_source, search_text, limit)
elif view == "not_interesting":
    st.subheader("Not interesting jobs")
    render_jobs_table("not_interesting", st, selected_source, search_text, limit)
elif view == "applied":
    st.subheader("Applied")
    render_jobs_table("applied", st, selected_source, search_text, limit)
elif view == "jobindex":
    render_jobindex(st)
elif view == "scrapers":
    render_scrapers(st)
elif view == "watchlist":
    render_watchlist(st)
else:
    st.error(f"Unknown view: {view}")
