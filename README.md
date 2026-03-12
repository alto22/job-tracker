Job Tracker
A personal job search tool for the Copenhagen market — built because existing platforms don't let you triage listings efficiently.
Scrapes job listings from Danish job platforms, stores them locally, and presents them one at a time for quick triage. Once you mark a listing as interesting or not interesting, it stays in that bucket — no more scrolling past the same irrelevant postings every day.
Features

Automated scraping from Danish job platforms (sitemap and paginator-based)
Local SQLite storage with timestamps — know when you first saw a listing
Streamlit dashboard with three views: triage queue, interesting, not interesting
One-click triage: mark a listing and move on — it won't appear in the queue again

Structure

jobfinder/ — scrapers and database helpers
app.py — Streamlit dashboard
scripts/ — CLI utilities for running scrapers and inspecting sitemaps

Status
Work in progress. Currently scraping one platform; additional sources and analytics views planned.
Requires Python 3.10+. See requirements.txt.