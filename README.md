# KartAI Commerce Bridge

Step 1 foundation for **KartAI Commerce Bridge** — a decoupled Next.js + TypeScript + Tailwind CSS dashboard frontend and a FastAPI + Uvicorn backend service.

> **Step 1 Scope:** Includes the dark SaaS dashboard shell with sidebar navigation, `GET /health` backend endpoint, architecture documentation, and root `.gitignore`. Database integration, AI orchestration, WhatsApp, Instagram, and Tanu integrations are deferred to later steps.

## Prerequisites

- **Node.js**: `24.19.0` (or Node 20+)
- **npm**: `11.17.0` (on Windows PowerShell, use `npm.cmd` if PowerShell script execution policy blocks `npm.ps1`)
- **Python**: `3.10.11`
- **Git**: Installed and initialized

## Project Structure

```text
KartAI-Commerce-Bridge/
├── .gitignore
├── README.md
├── docs/
│   └── architecture.md
├── backend/
│   ├── .env.example
│   ├── requirements.txt
│   ├── .venv/
│   └── app/
│       ├── __init__.py
│       └── main.py
└── frontend/
    ├── .env.example
    ├── package.json
    ├── next.config.ts
    ├── tsconfig.json
    └── src/
```

## Setup & Running Locally

### 1. Backend (FastAPI + Uvicorn)

Create the virtual environment inside `backend/.venv` (already created if you followed Step 1 setup) and install dependencies:

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Start the backend server on port `8000`:

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Verify the health endpoint:

```powershell
curl.exe -s http://127.0.0.1:8000/health
```

Expected JSON response:

```json
{
  "status": "ok",
  "service": "kartai-commerce-bridge-backend",
  "version": "0.1.0",
  "timestamp": "..."
}
```

### 2. Frontend (Next.js + TypeScript + Tailwind CSS)

Install dependencies and start the development server (use `npm.cmd` in Windows PowerShell):

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

Open [http://localhost:3000](http://localhost:3000) in your browser.

Optional environment variable (`frontend/.env.local`):

```env
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
```

## Documentation

See [docs/architecture.md](docs/architecture.md) for the initial system architecture and service boundaries.
