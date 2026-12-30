# Milestones

Each phase ends with passing checks and a review before the next one starts.

| Phase | Scope | Done when |
| --- | --- | --- |
| 1. Foundation | Structure, settings, health check, status page, checks | `scripts/check.ps1` passes and the page shows the real state of Ollama |
| 2. Ingestion | SQLite schema, import of a local folder, file discovery, change detection | Importing twice reports no changes; every skipped file has a reason |
| 3. Code parsing | Tree-sitter for Python, JavaScript and TypeScript; symbols and semantic chunks | Line ranges match the source exactly in fixture repositories |
| 4. Indexing | Ollama embeddings, ChromaDB, FTS5, incremental updates | Changing one file re-embeds only that file; an interrupted run recovers |
| 5. Retrieval | Hybrid search, rank fusion, optional reranking, evaluation set | Hybrid search is measured against vector-only and keyword-only search |
| 6. Answers | Prompts, streaming, citation checks, conversation history | Invented citations are removed in tests; unanswerable questions are declined |
| 7. Interface | Repository management, chat, source viewer | A user can import a repository, ask a question and open a citation |
| 8. Code relationships | Symbol references, architecture summaries, change impact | "What depends on this?" returns references with locations |
| 9. Release | Performance work, end-to-end tests, continuous integration, demo | A new user can follow the README on a clean Windows machine |

## Open questions

- **Phase 2:** import local folders only, or also clone from a Git URL? Local folders are the simpler start.
- **Phase 5:** which reranker, if any, is fast enough on the reference machine? This needs a measurement.
