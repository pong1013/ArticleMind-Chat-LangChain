# Transactional Knowledge Base publication

## Context

OwnChat targets a small personal deployment with local persistent storage. The administrator can modify source documents and model settings while a published Knowledge Base is available.

## Decision

Store draft sources, setup progress, and searchable text chunks with normalized embedding vectors in a process-owner-only SQLite database. Setup captures the draft sources and both model configurations, creates embeddings in bounded batches, and checks retrieval and an AI answer against the candidate before publication. A single transaction replaces the searchable chunks and the pinned chat and embedding configuration and advances the active version. Retrieval reads its version, model configurations and chunks in the same read transaction, so a concurrent publication cannot mix versions.

A failed or interrupted setup retains the previous active version. A subsequent setup rebuilds from the current draft; the active version remains available during the rebuild. Source changes are draft changes until a successful publish. The setup job and version counters share a persistent singleton row to prevent parallel setup jobs. On application startup, interrupted setup is marked failed, permitting retry.

## Consequences

A separate vector service is unnecessary for a small installation. Index sizes are bounded and retrieval performs an in-process cosine similarity search. Model credentials remain server-side in a restricted database file; old pinned credentials remain necessary until the next successful publication. Uploaded content and index data must be covered by the deployment's persistent storage and treated as administrator data.
