# Architecture

This document describes the target design. Only the parts marked **built** exist today; [milestones.md](milestones.md) says when the rest arrives.

## Overview

```mermaid
flowchart LR
    UI[Next.js UI] -->|HTTP| API[FastAPI]
    API --> ING[Ingestion] --> PAR[Parsing] --> IDX[Indexing]
    API --> RET[Retrieval] --> GEN[Generation]
    IDX --> SQL[(SQLite + FTS5)]
    IDX --> CH[(ChromaDB)]
    RET --> SQL
    RET --> CH
    IDX -->|embeddings| OLL[Ollama]
    RET -->|query embedding| OLL
    GEN -->|answers| OLL
```

Everything runs on one machine. The backend is a single process, with no separate queue or worker service.

## Backend modules

All live in `backend/src/repomind/`.

| Module | Responsibility | State |
| --- | --- | --- |
| `core` | Typed settings and shared data types | Built |
| `api` | Routes and response schemas, no business logic | Health check and repositories built |
| `generation` | Ollama client, prompts, citation checks | Client for model listing and embeddings built |
| `ingestion` | Import repositories, find files, detect changes | Built for local folders |
| `parsing` | Tree-sitter parsing, symbols, semantic chunks | Built |
| `indexing` | Embeddings and incremental index updates | Built |
| `retrieval` | Vector and keyword search, fusion, reranking | Planned |
| `storage` | SQLite and ChromaDB access | Built |

`api` calls the other modules; they never import from `api`. Only `storage` talks to the databases, and only `generation/ollama.py` talks to Ollama.

## Indexing

1. Find source files, respecting `.gitignore` and skipping binary and oversized files. Every skipped file is recorded with a reason.
2. Hash each file and compare it with the stored hash. Only new and changed files continue; deleted files leave the index.
3. Parse with Tree-sitter and cut chunks at function, class and method boundaries. A symbol too large for the embedding model is split at statement boundaries.
4. Store each chunk with its path, language, symbol name, and start and end lines.
5. Write metadata and full text to SQLite, and vectors to ChromaDB.

SQLite is the source of truth. The two stores cannot share a transaction, so the vector index is compared with SQLite instead of being marked as complete. An interrupted run is repaired by the next one.

### Import behaviour

- Every import reads and hashes every supported file. File times are not trusted, because some tools preserve them when content changes.
- Skipped folders such as `node_modules` are recorded once, not once per file inside.
- Links and Windows junctions are not followed, because they can form loops or leave the repository.
- Files must be UTF-8 and at most 1 MB by default (`REPOMIND_MAX_FILE_BYTES`).
- A file or folder that cannot be read keeps its previous records. It is reported as `unreadable`, not as removed.
- Each import is one SQLite transaction, so a failed import leaves the previous state intact.
- Only `.gitignore` files inside the imported folder apply. A parent folder's `.gitignore`, `.git/info/exclude` and the global Git ignore file are not read. Tracked files that match a rule are skipped too.

### Parsing behaviour

- Only new and changed files are parsed. Each file also stores the parser version that read it, so increasing `PARSER_VERSION` makes the next import parse every file again.
- A definition's line range includes its decorators and `export` keyword.
- JavaScript functions count as definitions when they have a name: variables, class fields, assignments such as `exports.run = ...`, and members of named objects. `memo`, `forwardRef` and `useCallback` are looked through. Other anonymous callbacks are not listed, but their code is still in a chunk.
- A file with syntax errors is still parsed as far as possible. It is stored with the first line that was not understood, and the import report counts such files.
- The TypeScript grammar does not know every construct. It wrongly flags `import("x").Type<T>` and `global { }`, which appear mostly in `.d.ts` files.

### Chunk rules

- A chunk is a run of whole lines, at most 2,000 characters, and its text matches the source exactly apart from Windows line endings. Only a single line above that limit is cut into several chunks.
- Chunks never overlap, and every line that contains a letter or digit is in one.
- A definition that fits stays in one chunk, together with the comments directly above it. A larger class is cut at its methods. A larger function is cut between statements, at the least nested one available.
- The limit is an estimate for the 2,048-token window that Ollama gives `nomic-embed-text` by default. In this project, large chunks need about 0.3 tokens per character. Very dense text can reach about one, which still fits.

### Index behaviour

- Importing updates SQLite and the full text index in one transaction. Embedding is a separate step that runs in the background, because it is much slower.
- Each chunk has a key derived from its repository, path, symbol and text. Its vector has the same key. Comparing the keys in both stores shows which vectors are missing or outdated, so there is no marker that a crash could leave wrong.
- Code that only moves within a file keeps its key and is not embedded again.
- The ChromaDB collection is named after the model, its digest and the text format. If one of them changes, all vectors are replaced.
- Ollama is told never to truncate. A chunk that is too long is tried again without its path and symbol, and is reported as a failure if that does not fit either.
- Repositories are indexed one at a time. The reason for a failed run is kept in memory, so after a restart its state is `incomplete` instead of `failed`.
- The full text index also stores the parts of camel case names, so `user name` finds `getUserName`.

## Answering

1. Embed the question, then run vector search and FTS5 search.
2. Merge the two rankings with reciprocal rank fusion, which needs no score calibration.
3. Optionally rerank the best candidates.
4. Give the model numbered chunks that fit the context budget, and require it to cite those numbers.
5. Turn the numbers into paths and lines from stored metadata. The model never writes a path or line number that is shown as a citation.
6. Remove citations that match no retrieved chunk and tell the user. If retrieval finds nothing relevant, say so and do not generate an answer.

These checks guarantee that a citation points to real, retrieved code. They cannot guarantee that the model read that code correctly, so the UI will show the cited source next to the answer.

"Which functions depend on this method?" needs a symbol reference index, not similarity search. Name-based references are approximate in dynamic languages and will be labelled that way.

## Errors

Ingestion and retrieval errors are stored or returned, never only logged. One file that fails to parse does not stop an indexing run, but it appears in the run's report. The health endpoint works the same way: it returns `degraded` with the cause.

## Privacy

- Settings reject any Ollama address that is not a loopback address.
- Settings also reject cloud model names, and models that Ollama would forward to another server count as not installed. A local Ollama address alone does not guarantee local inference.
- The Ollama client ignores proxy environment variables.
- Both development servers listen on `127.0.0.1`, and the API rejects requests addressed to any other host name. This stops a website from reaching it through DNS rebinding.
- ChromaDB telemetry is turned off, and its own embedding functions are not used.

## Hardware

The reference machine has an i7-1195G7, 16 GB of RAM and an MX350 with 2 GB of video memory. Qwen2.5 3B is not expected to fit fully on that GPU, so part of it should run on the CPU. This leads to four choices:

- Keep prompts small, starting from a context budget of about 4,000 tokens.
- Stream answers.
- Embed in small batches.
- Keep reranking optional and off by default until it has been measured.

## Decisions

| Decision | Reason |
| --- | --- |
| `httpx` instead of the Ollama SDK | Few endpoints are needed, and tests can replace the transport |
| Dependencies added in the phase that uses them | ChromaDB alone brings in dozens of packages |
| `pathspec` for `.gitignore` rules | Git's matching rules have many edge cases; a test compares the result with Git |
| ESLint 9 and TypeScript 6.0 | Plugins used by `eslint-config-next` 16 do not support ESLint 10 or TypeScript 7 yet |
| jsdom 27 | jsdom 31 needs a newer Node.js 22 release than the reference machine has |
