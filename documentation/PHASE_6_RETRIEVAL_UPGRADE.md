# Phase 6 — Retrieval Upgrade: Hybrid Search, MMR & Stratified Sampling

## Why This Phase Exists

Phase 5 shipped a FAISS vector index as the primary retrieval path, replacing naive LIKE
queries.  Phase 6 addresses the **three remaining retrieval gaps** identified during the
October 2026 context-bias audit and grounded in peer-reviewed literature.

Each improvement is independent and can ship alone.  They are ordered by impact-to-effort
ratio, not strict dependency.

---

## Opportunity 1 — Hybrid BM25 + Dense Search (SQLite FTS5)

### What we currently do
When vector search returns fewer than 5 qualifying results (score < 0.25), the system
falls back to `ILIKE "%keyword%"` substring matching on title, artist, genre, and style.
This is **not BM25** — it has no term-frequency weighting, no inverse-document-frequency,
and no length normalization.

### What the upgrade does
Replace the `search_tracks_by_keywords()` LIKE fallback with a proper **BM25 sparse
retrieval** layer using SQLite's built-in FTS5 full-text index, then merge it with the
existing FAISS dense scores via **Reciprocal Rank Fusion (RRF)**:

```
RRF(track) = Σ  1 / (k + rank_i(track))
             i ∈ {bm25, faiss}
```

where `k = 60` (the standard constant that prevents a rank-1 result from dominating).

### Why it helps
BM25 excels at exact-term recall (artist names, genre tags, specific album titles).
Dense FAISS excels at semantic similarity (mood, vibe, era).  Neither dominates alone.
The BEIR benchmark and the denser.ai 2026 Hybrid Search guide both show hybrid RRF
reliably outperforms either method in isolation by 10–20 % on recall@20.

For our use case the key win is **intent-rich queries that still name a specific artist**,
e.g. "something jazzy like Miles Davis" — the word "Miles Davis" gets exact BM25 recall
while "jazzy" is handled by dense similarity.

### How it will show up in practice
- Sample tracks in the LLM context will be more precisely relevant to the user's words.
- Prompts that name an artist or album directly will reliably surface that artist's tracks
  even when their embedding sits far from the mood query.
- The "no matches found" fallback path fires less often.

### Effort estimate
**Medium** — roughly 1–2 sessions.

1. Add a SQLite FTS5 virtual table (`tracks_fts`) on `(title, artist, album, genre, style)`
   populated at sync time.
2. Write `search_tracks_bm25(session, query)` in `library_search.py` using raw SQL
   `SELECT rowid, rank FROM tracks_fts WHERE tracks_fts MATCH ? ORDER BY rank`.
3. Write `reciprocal_rank_fusion(bm25_results, faiss_results, k=60)` in a new
   `retrieval.py` module.
4. Replace the `ILIKE` fallback in `build_context_pool()` with the hybrid fused result.
5. Add migration to create the FTS5 table for existing databases on startup.

**Files changed:** `library_search.py`, new `retrieval.py`, `sync.py` (FTS index rebuild
on sync), `prompt_processor.py` (wire new retrieval), `models/database.py` (migration).

**Test surface:** add `test_retrieval.py` with BM25 unit tests and fusion unit tests.

---

## Opportunity 2 — MMR Reranking for Context Diversity

### What we currently do
After retrieval (vector or keyword), the top-N tracks are taken as-is and injected into
the LLM context.  No diversity is enforced — if 10 semantically similar tracks all score
highly they all appear together, showing the LLM a narrow slice of the library.

### What the upgrade does
Apply **Maximal Marginal Relevance (MMR)** reranking to the retrieved candidate pool
before injecting into the prompt:

```
MMR(track) = argmax  [ λ · Sim(track, query)  −  (1−λ) · max Sim(track, already_selected) ]
             track ∉ S                                      s ∈ S
```

where `λ = 0.6` (relevance weighted slightly over diversity; tunable).

Starting from the top-1 track by pure similarity, MMR iteratively selects the next track
that is most relevant to the query **and** most different from what's already been selected.
This is an O(n²) reranking over at most 120 candidates, which is sub-millisecond on CPU.

### Why it helps
*"Read Between the Tracks"* (Hausberger, Jósár, Schedl — NLP4MusA 2026) demonstrates
that context injection with stratified/cluster-diverse samples produces measurably more
varied LLM playlist suggestions.  MMR is the algorithmic approximation of that cluster
diversity without requiring a pre-trained clustering step.

Concretely: if your library has 40 Beatles tracks and they all score high for "classic
rock", MMR would select 1–2 Beatles tracks and then diversify into Rolling Stones, Kinks,
Who, etc., giving the LLM a richer representation of the genre.

### How it will show up in practice
- The LLM sees a more genre/artist-diverse `## Sample Tracks` section.
- Playlists stop clustering around whichever artist happens to have the most tracks in
  your library AND highest embedding similarity.
- Works synergistically with the per-artist cap (already shipped in Phase 6 prep) but
  operates at the semantic level, not just artist name.

### Effort estimate
**Small** — roughly half a session.

1. Add `mmr_rerank(candidates, query_embedding, top_k, lam=0.6)` in `retrieval.py`
   (or `vector_index.py`).  The embedding for each candidate is already in the FAISS
   index; retrieve them by rating_key.
2. Call it inside `build_context_pool()` on the vector-search result set before
   `_tracks_to_strings_with_artist_cap()`.
3. Expose `lam` as a config parameter (`MMR_LAMBDA = 0.6` in `config.py`) so it can
   be tuned without code changes.

**Files changed:** `vector_index.py` (or new `retrieval.py`), `prompt_processor.py`,
`config.py`.

**Test surface:** pure-Python unit test for MMR correctness (verify the diversity
property: second selected item has lower similarity to first than a greedy pick would).

---

## Opportunity 3 — Stratified Cluster-Based Sampling

### What we currently do
Even with shuffled genres and `ORDER BY RANDOM()`, the random sample is drawn uniformly
from all tracks.  A library with 2,000 rock tracks and 50 jazz tracks will produce a
random sample that is 97.5 % rock, giving the LLM almost no jazz context even for a
jazz-leaning query that didn't match the vector threshold.

### What the upgrade does
Cluster all track embeddings once (at sync time) using **k-means** (k = 20–40 clusters),
then perform **stratified sampling**: draw `MAX_CONTEXT_ITEMS / k` tracks from each
cluster for the null-intent random-sample path.

For the intent-aware path, weight cluster sampling by semantic similarity between the
intent vector and each cluster centroid — closer clusters get more slots.

### Why it helps
*"Read Between the Tracks"* (NLP4MusA 2026) uses exactly this approach and demonstrates
richer playlist diversity.  *"Retrieval Augmented Generation of Symbolic Music with LLMs"*
(arXiv 2311.10384) cites cluster-stratified retrieval as the primary mitigation for
alphabetical / popularity bias.

The practical gain is most visible for genre-diverse libraries: a broad prompt like
"play the plex" (null intent) will now guarantee the LLM sees representatives from every
musical neighbourhood in the library, not just the statistically dominant genres.

### How it will show up in practice
- Null-intent playlists stop being dominated by whichever genre has the most tracks.
- Genre-diverse libraries produce genuinely varied broad playlists instead of de facto
  "most-common-genre" playlists.
- The cluster centroids also enable a faster "which cluster is this query closest to?"
  lookup that can supplement or replace the full FAISS search for coarse routing.

### Effort estimate
**Medium-large** — roughly 2–3 sessions.

1. After `build_vector_index()` completes, run k-means on the embeddings
   (`faiss.Kmeans` or `sklearn.cluster.KMeans`) and persist cluster assignments
   alongside the existing `vector_index_keys.json`.
2. Add `get_stratified_sample_tracks(session, cluster_assignments, top_k_clusters=None)`
   to `library_search.py`.  For null intent use uniform cluster weighting; for intent
   use centroid cosine similarity.
3. Replace `get_random_sample_tracks()` with the stratified version in
   `build_context_pool()`.
4. Add cluster rebuild to the post-sync pipeline in `sync.py` (runs after
   `build_vector_index()`).

**Files changed:** `vector_index.py` (cluster build + persist), `library_search.py`,
`prompt_processor.py`, `sync.py`, new `db/cluster_assignments.json`.

**Test surface:** verify cluster count is respected, stratification distributes slots
across clusters, intent-weighted sampling puts more weight on closest cluster.

---

## Summary Table

| # | Opportunity | Effort | Primary Benefit | Key Reference |
|---|-------------|--------|-----------------|---------------|
| 1 | Hybrid BM25 + Dense (RRF) | Medium | Exact-term recall meets semantic similarity | BEIR benchmark; denser.ai 2026 |
| 2 | MMR Reranking | Small | Diversity-aware context injection, no cluster needed | NLP4MusA 2026 (Hausberger et al.) |
| 3 | Stratified Cluster Sampling | Medium-large | Genre/style diversity for null-intent and broad queries | arXiv 2311.10384; NLP4MusA 2026 |

Start with **Opportunity 2 (MMR)** — highest impact-to-effort ratio, no new dependencies,
and it directly amplifies the per-artist cap already shipped in Phase 6 prep.
