# KartAI Commerce Bridge — Initial Architecture (Step 1)

## Overview

Step 1 establishes the decoupled full-stack foundation for **KartAI Commerce Bridge**:

- **Frontend (`frontend/`)**: Next.js (App Router) + TypeScript + Tailwind CSS providing a responsive dark SaaS dashboard shell with sidebar navigation and live backend health telemetry.
- **Backend (`backend/`)**: FastAPI + Uvicorn ASGI service exposing `GET /health` and CORS configuration for local frontend-to-backend verification.

> **Step 1 Scope Boundary:** Database integration, AI orchestration, WhatsApp, Instagram, and Tanu integrations are intentionally excluded in this phase and will be layered onto dedicated modules in subsequent steps.

## High-Level Component Flow

```mermaid
flowchart LR
    U["Operator Browser"] -->|HTTP :3000| FE["Next.js Frontend (TypeScript + Tailwind)"]
    FE -->|GET /health :8000| BE["FastAPI Backend (Uvicorn)"]
```

## Repository Structure

```text
KartAI-Commerce-Bridge/
├── .gitignore
├── README.md
├── docs/
│   └── architecture.md
├── backend/
│   ├── .env.example
│   ├── requirements.txt
│   ├── .venv/               # Local Python 3.10 virtual environment (gitignored)
│   └── app/
│       ├── __init__.py
│       └── main.py          # FastAPI entrypoint & GET /health
└── frontend/
    ├── .env.example
    ├── package.json
    ├── next.config.ts
    ├── tsconfig.json
    └── src/
        └── app/             # Next.js App Router pages, layout & dashboard UI
```

## Service Boundaries & Configuration

### Backend (`backend/app/main.py`)
- **Runtime**: Python 3.10.11 inside `backend/.venv`.
- **Framework**: FastAPI served via Uvicorn (`app.main:app`).
- **CORS**: Reads `CORS_ORIGINS` (comma-separated, defaults to `http://localhost:3000,http://127.0.0.1:3000`).
- **Endpoints (Step 1)**:
  - `GET /`: Returns basic service metadata and discovery links.
  - `GET /health`: Returns JSON health status (`status`, `service`, `version`, `timestamp`).

### Frontend (`frontend/`)
- **Framework**: Next.js App Router with React, TypeScript, and Tailwind CSS.
- **Configuration**: Reads `NEXT_PUBLIC_API_BASE_URL` (defaults to `http://127.0.0.1:8000`).
- **UI Architecture**:
  - Persistent desktop sidebar navigation (`<aside>`) paired with an accessible mobile slide-out `<dialog>` navigation drawer.
  - Dark SaaS surface palette using root `color-scheme: dark` and semantic CSS landmarks (`<nav>`, `<main>`, `<header>`).
  - Dashboard sections prepared as structural placeholders for upcoming Commerce Bridge modules (Overview, Channels, Orders, Catalog, Automation, Settings).
