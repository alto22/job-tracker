"""
NLP pipeline for Jobindex jobs: preprocess → embed → cluster.

Fills text_for_embedding (cleaned title+snippet), embedding_blob (vectors), and cluster_id (DBSCAN).
After running, the dashboard cluster filter will show top clusters.

Embed backends:
  --embed-backend tfidf   Uses only sklearn (TF-IDF + SVD). No PyTorch; use if torch DLL errors on Windows.
  --embed-backend transformers  Uses sentence-transformers (better quality, needs PyTorch).

Text source for embedding (--text-source): title | title_snippet | title_snippet_description.
  title = titles only (good for testing). title_snippet = title + listing snippet. title_snippet_description = + full ad text when present.

Run from project root:
  python sandbox/jobindex_selenium/nlp_pipeline.py --text-source title --eps 1.2   # titles only
  python sandbox/jobindex_selenium/nlp_pipeline.py --embed-backend tfidf
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Danish stopwords (common words to drop for embedding)
DANISH_STOP = frozenset(
    """
    og i til er med for på som det en et den der har vi de af kan skal
    vil være blevet bliver have har været dette deres ud fra efter
    eller også over under igen når alle andre selv ind til at
    """.split()
)


def clean_for_embedding(*parts: str) -> str:
    """Concatenate parts, lowercase, remove Danish stopwords, normalize whitespace."""
    text = " ".join(p or "" for p in parts).lower()
    words = re.findall(r"[a-zæøå0-9]+", text)
    kept = [w for w in words if w not in DANISH_STOP and len(w) > 1]
    return " ".join(kept).strip() or " "


def step_preprocess(db_path: Path, text_source: str = "title") -> None:
    from jobfinder.jobindex_db import get_all_job_texts, set_text_for_embedding

    rows = get_all_job_texts(db_path)
    print(f"Preprocessing {len(rows)} jobs (text_source={text_source})...")
    for i, (job_id, title, snippet, full_description) in enumerate(rows):
        if text_source == "title":
            text = clean_for_embedding(title or "")
        elif text_source == "title_snippet":
            text = clean_for_embedding(title or "", snippet or "")
        else:
            # title_snippet_description
            text = clean_for_embedding(title or "", snippet or "", full_description or "")
        set_text_for_embedding(job_id, text, db_path)
        if (i + 1) % 500 == 0:
            print(f"  {i + 1}/{len(rows)}")
    print("Preprocess done.")


def _embed_tfidf(db_path: Path, n_components: int = 128) -> None:
    """Embed using TF-IDF + TruncatedSVD (sklearn only; no PyTorch)."""
    from jobfinder.jobindex_db import get_all_embedding_inputs, set_embedding
    from sklearn.decomposition import TruncatedSVD
    from sklearn.feature_extraction.text import TfidfVectorizer

    rows = get_all_embedding_inputs(db_path)
    if not rows:
        print("No text_for_embedding found. Run --step preprocess first.")
        return
    job_ids = [r[0] for r in rows]
    texts = [r[1] or " " for r in rows]
    print(f"Embedding {len(texts)} texts with TF-IDF + SVD (n_components={n_components})...")
    vectorizer = TfidfVectorizer(max_features=10_000, min_df=2, max_df=0.95, sublinear_tf=True)
    X_tfidf = vectorizer.fit_transform(texts)
    n_comp = max(1, min(n_components, X_tfidf.shape[0], X_tfidf.shape[1]))
    svd = TruncatedSVD(n_components=n_comp, random_state=42)
    X = svd.fit_transform(X_tfidf)
    for jid, row in zip(job_ids, X):
        set_embedding(jid, row.tolist(), db_path)
    print("Embed done (tfidf).")


def _embed_transformers(db_path: Path, batch_size: int = 64) -> None:
    """Embed using sentence-transformers (requires PyTorch)."""
    from jobfinder.jobindex_db import get_all_embedding_inputs, set_embedding
    from sentence_transformers import SentenceTransformer

    rows = get_all_embedding_inputs(db_path)
    if not rows:
        print("No text_for_embedding found. Run --step preprocess first.")
        return
    job_ids = [r[0] for r in rows]
    texts = [r[1] or " " for r in rows]
    print(f"Embedding {len(texts)} texts with sentence-transformers (batch_size={batch_size})...")
    model = SentenceTransformer("paraphrase-multilingual-MiniLM-L12-v2")
    for i in range(0, len(texts), batch_size):
        batch = texts[i : i + batch_size]
        batch_ids = job_ids[i : i + batch_size]
        vecs = model.encode(batch, show_progress_bar=False)
        for jid, vec in zip(batch_ids, vecs):
            set_embedding(jid, vec.tolist(), db_path)
        print(f"  {min(i + batch_size, len(texts))}/{len(texts)}")
    print("Embed done (transformers).")


def step_embed(db_path: Path, batch_size: int = 64, embed_backend: str = "tfidf") -> None:
    from jobfinder.jobindex_db import get_all_embedding_inputs

    rows = get_all_embedding_inputs(db_path)
    if not rows:
        print("No text_for_embedding found. Run --step preprocess first.")
        return
    if embed_backend == "tfidf":
        _embed_tfidf(db_path)
    else:
        _embed_transformers(db_path, batch_size=batch_size)


def _make_cluster_label(titles: list[str], max_words: int = 2) -> str:
    """Build a 1–2 word label from the most common non-stopwords in the titles."""
    from collections import Counter

    all_words: list[str] = []
    for t in titles:
        if not (t or t.strip()):
            continue
        words = re.findall(r"[a-zæøå0-9]+", t.lower())
        all_words.extend(w for w in words if w not in DANISH_STOP and len(w) > 1)
    if not all_words:
        return ""
    counts = Counter(all_words)
    top = [word for word, _ in counts.most_common(max_words)]
    return " ".join(top).strip() or ""


def step_cluster(
    db_path: Path,
    min_cluster_size: int = 3,
    eps: float = 0.45,
) -> None:
    from jobfinder.jobindex_db import (
        get_jobs_with_embeddings,
        get_titles_by_cluster,
        set_cluster_id_batch,
        set_cluster_label,
    )

    job_ids, vectors = get_jobs_with_embeddings(db_path)
    if not job_ids:
        print("No embeddings found. Run --step embed first.")
        return
    import numpy as np
    from sklearn.cluster import DBSCAN

    X = np.array(vectors, dtype=np.float32)
    # L2-normalize so euclidean distance ≈ cosine distance; eps then in ~0.2–0.6 often works better
    norms = np.linalg.norm(X, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    X = X / norms
    print(f"Clustering {len(job_ids)} vectors (min_samples={min_cluster_size}, eps={eps}, normalized)...")
    clusterer = DBSCAN(eps=eps, min_samples=min_cluster_size, metric="euclidean")
    labels = clusterer.fit_predict(X)
    # DBSCAN uses -1 for noise; we keep as None in DB
    mapping = [(jid, int(lbl) if lbl >= 0 else None) for jid, lbl in zip(job_ids, labels)]
    set_cluster_id_batch(mapping, db_path)
    n_clusters = len(set(l for l in labels if l >= 0))
    n_noise = sum(1 for l in labels if l < 0)
    print(f"Cluster done: {n_clusters} clusters, {n_noise} noise.")
    # Assign 1–2 word labels from most common title terms per cluster
    for cid in sorted(set(l for l in labels if l >= 0)):
        titles = get_titles_by_cluster(int(cid), db_path)
        label = _make_cluster_label(titles)
        if label:
            set_cluster_label(int(cid), label, db_path)
            print(f"  Cluster {cid}: \"{label}\"")
    if n_clusters == 0 and len(job_ids) >= min_cluster_size:
        print("  -> All points were treated as noise. Vectors are L2-normalized; try --eps 0.4 or 0.5 (or 0.3 for tighter clusters).")


def main() -> int:
    from jobfinder.settings import JOBINDEX_DB_PATH

    p = argparse.ArgumentParser(description="Jobindex NLP pipeline: preprocess → embed → cluster")
    p.add_argument("--step", choices=["preprocess", "embed", "cluster"], default=None, help="Run only this step (default: all)")
    p.add_argument("--db", default=None, help="Path to jobindex DB (default: jobindex_jobs.db)")
    p.add_argument("--text-source", choices=["title", "title_snippet", "title_snippet_description"], default="title", help="What to embed: title only, title+snippet, or +full description")
    p.add_argument("--embed-backend", choices=["tfidf", "transformers"], default="tfidf", help="tfidf = sklearn only (no PyTorch); transformers = sentence-transformers")
    p.add_argument("--batch-size", type=int, default=64, help="Embedding batch size (transformers only)")
    p.add_argument("--min-cluster-size", type=int, default=3, help="DBSCAN min_samples")
    p.add_argument("--eps", type=float, default=0.45, help="DBSCAN max distance (vectors are L2-normalized; try 0.3–0.6)")
    args = p.parse_args()

    db_path = Path(args.db) if args.db else JOBINDEX_DB_PATH
    if not db_path.is_file():
        print(f"DB not found: {db_path}. Run the collection first.")
        return 1

    from jobfinder.jobindex_db import init_schema
    init_schema(db_path)

    steps = [args.step] if args.step else ["preprocess", "embed", "cluster"]
    for step in steps:
        if step == "preprocess":
            step_preprocess(db_path, text_source=args.text_source)
        elif step == "embed":
            step_embed(db_path, batch_size=args.batch_size, embed_backend=args.embed_backend)
        elif step == "cluster":
            step_cluster(db_path, min_cluster_size=args.min_cluster_size, eps=args.eps)
    return 0


if __name__ == "__main__":
    sys.exit(main())
