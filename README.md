# repoMind

An AI-powered assistant that understands entire software repositories and answers technical questions using Retrieval-Augmented Generation (RAG).

RepoMind runs entirely on your machine. Models are served by [Ollama](https://ollama.com), there are no paid APIs, and the backend refuses to start if it is pointed at a remote model server.

> **Status: Phase 3 (code parsing).** You can import a local folder through the API and see its files, their functions and classes, what changed and everything that was skipped. Asking questions does not work yet. See the [milestones](docs/milestones.md).

## Requirements

- Python 3.12 or newer
- Node.js 22.12 or newer
- Ollama, with about 2.5 GB of disk space for the two models

## Setup

Run these in PowerShell from the repository root.

```powershell
# Backend
cd backend
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"

# Frontend
cd ..\frontend
npm install
cd ..

# Models (after installing Ollama)
ollama pull qwen2.5:3b-instruct
ollama pull nomic-embed-text
```

The defaults need no configuration. To change them, copy `backend/.env.example` to `backend/.env`, or `frontend/.env.example` to `frontend/.env.local`.

## Run

Use two terminals, both starting at the repository root.

```powershell
cd backend
.venv\Scripts\python -m uvicorn repomind.main:create_app --factory --reload
```

```powershell
cd frontend
npm run dev
```

Open <http://localhost:3000>. The API documentation is at <http://127.0.0.1:8000/docs>.

## Import a repository

The web page has no import form yet, so use the API. With the backend running:

```powershell
$body = @{ path = 'C:\path\to\project' } | ConvertTo-Json
Invoke-RestMethod http://127.0.0.1:8000/api/repositories -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($body))
```

Run it again after editing the project to see what changed. `GET /api/repositories/{id}/files` lists the imported files, and `GET /api/repositories/{id}/skipped` lists what was left out and why. `GET /api/repositories/{id}/outline?path=src/app.py` shows the functions, classes and chunks of one file with their line numbers. Importing only reads your project. Results are stored in `data/`.

## Check

```powershell
powershell -ExecutionPolicy Bypass -File scripts\check.ps1
```

This runs linting, type checks, tests and a production build.

## Documentation

- [Architecture](docs/architecture.md)
- [Milestones](docs/milestones.md)
