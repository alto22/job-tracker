# Project structure

```
CPH_Jobs/
├── app.py                 # Streamlit entrypoint
├── requirements.txt
├── README.md
├── docs/
│   └── PROJECT_STRUCTURE.md
├── jobfinder/             # Importable package (DB, scrapers, settings)
│   ├── db.py
│   ├── jobindex_db.py
│   ├── models.py
│   ├── settings.py        # DB_PATH, JOBINDEX_DB_PATH (local files)
│   ├── sitemap.py
│   ├── utils.py
│   └── scrapers/
│       └── it_jobbank.py
└── sandbox/               # Not required to run the main app
    ├── README.md
    ├── cph_jobindex_scraper.py   # HTTP-only Jobindex experiment (no browser)
    ├── storkoebenhavn_demo_scraper.py
    └── jobindex_selenium/
        ├── README.md
        ├── run_collection.py     # Main Jobindex area collection → SQLite
        ├── fetchers.py           # Selenium / Playwright
        ├── parse_snapshots.py
        ├── nlp_pipeline.py       # Optional: embeddings + DBSCAN clusters
        ├── test_fetchers.py
        └── snapshots/            # Small HTML fixtures for tests
```

## Local-only files (gitignored)

- `jobs.db` — main dashboard database  
- `jobindex_jobs.db` — Jobindex listings + triage  
- `*.db-wal`, `*.db-shm` — SQLite write-ahead / shared memory (never commit)  
- `.env` — secrets if you add any later  

## Running things

| Goal | Command |
|------|---------|
| Dashboard | `streamlit run app.py` |
| Jobindex collection | `python sandbox/jobindex_selenium/run_collection.py ...` |
| Optional NLP / clusters | `python sandbox/jobindex_selenium/nlp_pipeline.py --help` |
| HTTP Jobindex test | `python sandbox/cph_jobindex_scraper.py --areas 2 --pages 1` |
