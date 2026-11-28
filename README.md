# KartAI Commerce Bridge

Full-stack multi-tenant commerce operations platform combining a **Next.js 16** Seller Dashboard (`frontend/`) with a **FastAPI + SQLAlchemy 2.x + PostgreSQL** backend (`backend/`), backed by **Supabase PostgreSQL**, **Alembic** migrations, and a modular **AI Assistant** tool/provider engine.

## Current Project State

- **Database & Migrations**: 11 PostgreSQL tables managed with Alembic (`sellers`, `stores`, `products`, `inventory`, `customers`, `orders`, `order_items`, `channels`, `conversations`, `messages`, `ai_action_logs`).
- **Backend REST API (`/api/v1`)**: Store-scoped CRUD and operational endpoints for **Products**, **Inventory**, **Orders**, **Customers**, plus health checks (`/health`, `/health/db`) and a dev-only local demo store endpoint (`/api/v1/demo-store`).
- **Seller Dashboard (`frontend/`)**: Responsive multi-page Next.js App Router dashboard with dark charcoal sidebar, light workspace, and subtle red accents across **Overview**, **Products**, **Inventory**, **Orders**, **Customers**, **AI Assistant**, **Channels**, and **Settings**.
- **AI Assistant Engine (`backend/app/assistant/`)**: Role-scoped read-only business tools (`search_products`, `check_stock_availability`, `track_order`, `get_todays_orders`, `get_sales_summary`, `get_low_stock_products`) and interchangeable **OpenAI** (`OpenAIResponsesProvider`) and **Google Gemini** (`GeminiInteractionsProvider`) adapters. Public assistant HTTP routes and WhatsApp/Instagram channel webhooks are scheduled for upcoming stages.

## Architecture & Directory Layout

```text
KartAI-Commerce-Bridge/
├── .gitignore
├── README.md
├── docs/
│   └── architecture.md
├── backend/
│   ├── .env.example
│   ├── alembic.ini
│   ├── requirements.txt
│   ├── alembic/
│   │   └── versions/
│   ├── app/
│   │   ├── main.py                  # FastAPI app, CORS, /health, /health/db
│   │   ├── api/v1/                  # products, inventory, orders, customers, demo
│   │   ├── assistant/               # tools, permissions, registry, service, providers
│   │   ├── db/                      # SQLAlchemy Base & Psycopg 3 session engine
│   │   ├── models/                  # 11 SQLAlchemy 2.x ORM models
│   │   └── schemas/                 # Pydantic v2 request/response schemas
│   ├── scripts/
│   │   └── seed_demo_store.py       # Idempotent dev-only demo seller & store seeder
│   └── tests/                       # 44 PostgreSQL integration & provider tests
└── frontend/
    ├── .env.example
    ├── .gitignore
    ├── next.config.ts
    ├── package.json
    └── src/
        ├── app/                     # App Router pages (/, /products, /inventory, /orders, /customers, /assistant, /channels, /settings)
        ├── components/              # AppShell, StoreProvider, Views, ModalDialog, UI primitives
        └── lib/                     # Typed FastAPI client (api.ts), types.ts, format.ts
```

## Prerequisites

- **Python**: `3.10.11` (3.10+)
- **Node.js**: `24.19.0` (Node 20+) & **npm** (`npm.cmd` on Windows PowerShell if `.ps1` script execution is restricted)
- **PostgreSQL**: Supabase PostgreSQL (or compatible PostgreSQL 14+ with `sslmode=require`)

## Environment Configuration

Copy the example environment templates and populate local secrets in `.env` / `.env.local` (never commit `.env` files):

### Backend (`backend/.env`)

Reference [backend/.env.example](backend/.env.example):

```env
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
HOST=127.0.0.1
PORT=8000
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/postgres?sslmode=require
APP_ENV=development
ENABLE_DEMO_STORE=false
DEMO_STORE_ID=
ASSISTANT_PROVIDER=gemini
OPENAI_API_KEY=
OPENAI_MODEL=gpt-6-luna
GEMINI_API_KEY=
GEMINI_MODEL=gemini-3.8-flash
```

- **AI Providers**: `ASSISTANT_PROVIDER` selects `"openai"` (default if unset) or `"gemini"`. Set the corresponding `OPENAI_API_KEY` or `GEMINI_API_KEY`.
- **Demo Store Guard**: `GET /api/v1/demo-store` returns the configured `DEMO_STORE_ID` only when `APP_ENV != "production"` and `ENABLE_DEMO_STORE=true`.

### Frontend (`frontend/.env.local`)

Reference [frontend/.env.example](frontend/.env.example):

```env
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
```

## Setup & Running Locally

### 1. Backend Setup & Database Migrations

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
```

### 2. Seed Local Demo Seller & Store (Development Only)

Run the idempotent seeder to create `KartAI Demo Seller` and `KartAI Demo Store` (re-running will not create duplicate records, and `--configure-env` writes `ENABLE_DEMO_STORE=true` and `DEMO_STORE_ID` to `backend/.env`):

```powershell
cd backend
.\.venv\Scripts\python.exe scripts\seed_demo_store.py --configure-env
```

### 3. Start Backend & Frontend

Backend (`http://127.0.0.1:8000`):

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Frontend (`http://localhost:3000`):

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

## APIs & Dashboard Routes

### Backend Endpoints

- **Health**: `GET /`, `GET /health`, `GET /health/db`
- **Products** (`/api/v1/products`): `POST`, `GET` (paginated + `search`, `category`, `is_active`), `GET /{product_id}`, `PATCH /{product_id}`, `DELETE /{product_id}` (soft deactivation)
- **Inventory** (`/api/v1/inventory`): `POST`, `GET` (paginated + `stock_status`, `low_stock_only`, `product_id`), `GET /product/{product_id}`, `GET /{inventory_id}`, `PATCH /{inventory_id}` (`available_quantity` or atomic `quantity_delta`, plus `low_stock_threshold`)
- **Orders** (`/api/v1/orders`): `POST` (server-side pricing & row-locked stock deduction), `GET` (paginated + `status`, `search`, `customer_id`, `channel_id`), `GET /{order_id}`, `GET /{order_id}/items`, `PATCH /{order_id}` (validated status transitions & single-restore stock on cancellation)
- **Customers** (`/api/v1/customers`): `POST`, `GET` (paginated + `search`, `name`, `phone`, `email`), `GET /{customer_id}`, `PATCH /{customer_id}` (`DELETE` returns `409` to preserve historical integrity)
- **Demo Store** (`/api/v1/demo-store`): `GET` (dev-only configured store lookup)

Every `/api/v1/*` operational route enforces strict `store_id` tenant scoping.

### Seller Dashboard Routes

- `/` — **Overview**: Live KPIs, realized revenue breakdown, daily sales bar chart, top-selling items, recent orders, and low-stock watchlist
- `/products` — **Products**: Search, category/active filters, add/edit/view/soft-deactivate catalog items
- `/inventory` — **Inventory**: Stock status badges (`in_stock`, `low_stock`, `out_of_stock`), filters, quick `-1`/`+1` adjustments, exact/delta modal, and stock initialization
- `/orders` — **Orders**: Status filter, order-number search, customer details, line items, notes, and validated status transitions
- `/customers` — **Customers**: Directory search, add/edit profile with phone/email normalization, WhatsApp/Instagram IDs, and customer order history
- `/assistant` — **AI Assistant**: Stage 1 readiness status (awaiting public chat route)
- `/channels` — **Channels**: Stage 1 readiness status for WhatsApp & Instagram connectors
- `/settings` — **Settings**: Store scope switcher, API URL, `/health` + `/health/db` diagnostics

## Verification & Testing

Run the full backend integration & unit test suite (requires PostgreSQL connectivity in `backend/.env`):

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -v
```

Run frontend TypeScript, ESLint, and production build checks:

```powershell
cd frontend
.\node_modules\.bin\tsc.cmd --noEmit
npm.cmd run lint
npm.cmd run build
```
