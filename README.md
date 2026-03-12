# Job Tracker
A personal job search tool for the Copenhagen market. Built because existing platforms have no good way to triage listings: you end up scrolling past the same irrelevant postings every day.
Scrapes job listings from Danish job platforms, stores them locally, and presents them one at a time. Mark a listing as interesting or not interesting and it stays in that bucket. The triage queue only shows listings you haven't seen yet.

## Features

- Automated scraping from Danish job platforms
- Local SQLite storage with first-seen timestamps
- Streamlit dashboard with three views: triage queue, interesting, not interesting
- One-click triage that persists across sessions

## Structure

- jobfinder/ — scrapers and database helpers
- app.py — Streamlit dashboard
- scripts/ — CLI utilities for running scrapers and inspecting sitemaps

## Status
- Work in progress. One platform connected so far. More sources and analytics views planned.
- Requires Python 3.10+. See requirements.txt.
