# KartAI Commerce Bridge

**Team 01-Encoder**

KartAI Commerce Bridge is a full-stack, multi-tenant commerce operations platform uniting a **Next.js 16** Seller Dashboard and Buyer Storefront with a **FastAPI + SQLAlchemy 2.x + Supabase PostgreSQL** backend, an operational **WhatsApp-style commerce simulator**, and a role-scoped **Seller AI Assistant** backed by Google Gemini and a deterministic database-backed fallback.

---

## Problem Statement

Independent and growing retail businesses often run storefront orders, inventory spreadsheets, and customer messaging across disconnected tools:

- Stock counts drift when chat orders and storefront orders are tracked manually without row-level concurrency locks.
- Sellers spend significant time answering repetitive buyer inquiries ("What is available under ₹500?", "Is this item in stock?", "Where is my order?") or summarizing daily orders, realized sales, and low-stock items.
- Unbounded LLM retries or free-tier quota limits can stall interactive seller and buyer workflows if there is no deterministic database-backed fallback.

## Solution & Key Features

KartAI Commerce Bridge centralizes catalog, inventory, customer, order, storefront checkout, and AI-assisted workflows on top of a single store-scoped PostgreSQL database:

- **Store-Isolated Operations API**: Every `/api/v1/*` operational route enforces strict `store_id` isolation using composite store-scoped foreign keys.
- **Seller Operations Dashboard**: Live overview KPIs, product CRUD with soft deactivation, atomic stock adjustments, order lifecycle transitions, and customer profiles.
- **Buyer Storefront & Idempotent Checkout**: Public demo-store catalog (`/shop`), persistent cart, pre-checkout live stock verification, client-generated `checkout_token` idempotency, row-locked (`SELECT ... FOR UPDATE`) stock deduction, and server-side total calculation (`/shop/checkout`).
- **Seller AI Assistant (`/assistant`)**: Live Google Gemini (`gemini-3.8-flash`) integration with read-only seller tools (`get_todays_orders`, `get_sales_summary`, `get_low_stock_products`) plus an automatic **deterministic database-backed fallback** on quota/rate-limit (`429`), timeout (`504`/`408`), or temporary provider outage (`5xx`/network errors), clearly badged in both the API payload and UI as **`Database-backed fallback`**.
- **WhatsApp Commerce Simulator (`/channels`)**: Interactive browser-based WhatsApp thread simulator backed by persisted `channels`, `conversations`, and `messages` tables, bounded 5-second Gemini latency, deterministic live-catalog/order-tracking fallback, in-chat stock checks, and idempotent order confirmation. *(Note: this is a local simulator and does not send external WhatsApp messages via Meta Cloud API.)*

---

## Architecture Overview

```mermaid
flowchart TB
    Seller["Seller Browser (localhost:3000)"] -->|"Seller Dashboard & Copilot UI"| NextFE["Next.js 16 App Router Frontend"]
    Buyer["Buyer Browser (/shop & /channels)"] -->|"Storefront & WhatsApp Simulator UI"| NextFE
    NextFE -->|"REST JSON (CORS: localhost:3000, 127.0.0.1:3000)"| FastAPI["FastAPI Backend (127.0.0.1:8000)"]

    subgraph Backend["Backend Services (backend/app)"]
        FastAPI --> Ops["CRUD & Storefront Routers (/api/v1)"]
        FastAPI --> SellerAI["Seller Assistant Route (/api/v1/assistant/seller/chat)"]
        FastAPI --> Sim["WhatsApp Simulator Route (/api/v1/simulator/whatsapp)"]
        SellerAI -->|"Primary LLM (30s timeout)"| LLM["Gemini / OpenAI Adapter"]
        Sim -->|"Bounded LLM (5s fail-fast)"| LLM
        SellerAI -->|"On 429 / Timeout / 5xx"| SellerFB["Seller Deterministic Fallback"]
        Sim -->|"On 429 / Timeout / 5xx"| BuyerFB["Buyer Deterministic Fallback"]
        Ops --> DB[("Supabase PostgreSQL")]
        SellerFB -->|"Read-only seller tools"| DB
        BuyerFB -->|"Read-only buyer tools"| DB
        LLM -.->|"Tool calls"| DB
    end
```

---

## Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Frontend** | Next.js `16.4.6` (App Router), React `19.3.0`, TypeScript `5`, Tailwind CSS `4.3.3` |
| **Backend API** | FastAPI `0.162.5`, Python `3.10+`, Pydantic `2.14.4`, Uvicorn `0.54.0` |
| **Database & ORM** | Supabase PostgreSQL (`sslmode=require`), SQLAlchemy `2.0.58`, Alembic `1.20.1`, Psycopg `3.3.9` |
| **AI & Fallback** | `google-genai` (`2.33.0`, Interactions API), `openai` (`3.60.0`, optional adapter), deterministic SQLAlchemy-backed seller & buyer tool fallbacks |
| **Testing** | `pytest` (`9.2.0`), FastAPI `TestClient`, ESLint `9`, TypeScript compiler (`tsc --noEmit`) |

---

## Application Modules

### Seller Operations Workspace
- **Seller Dashboard (`/`)**: Live store metrics (`Total Orders`, `Today's Orders`, `Realized Revenue` vs. `Pending` totals, `Total Products`, `Low-Stock Alerts`), recent orders, daily sales chart, top-selling products, and low-stock watchlist.
- **Product Management (`/products`)**: Create, edit, inspect, filter by category/status, search, and soft-deactivate (`DELETE`) products without deleting historical order line items.
- **Inventory Management (`/inventory`)**: Track stock quantities and thresholds (`in_stock`, `low_stock`, `out_of_stock`), filter low-stock items, apply quick `-1`/`+1` steppers, adjust quantities atomically (`available_quantity` or `quantity_delta`), and initialize inventory for untracked products.
- **Order Management (`/orders`)**: Filter by status (`pending`, `confirmed`, `paid`, `fulfilled`, `cancelled`, `refunded`), search by order number, inspect line items and customer details, and execute validated status transitions (cancelling an order restores inventory once via `stock_restored_at`).
- **Customer Management (`/customers`)**: Search customer directory, create/edit customer profiles with phone/email normalization and WhatsApp/Instagram handles, and view customer order history (`DELETE` returns `409 Conflict` to preserve historical order integrity).
- **Seller AI Assistant (`/assistant`)**: Natural-language seller copilot restricted to the configured demo store and `role="seller"`, showing executed tool traces (`Today's Orders`, `Sales Summary`, `Low-Stock Products`), provider/model attribution, or the **`Database-backed fallback`** badge when fallback answers are served.
- **WhatsApp-Style Commerce Simulator (`/channels`)**: Multi-thread buyer conversation simulator using persisted `channels`, `conversations`, and `messages` rows for interactive product discovery, live stock checks, and in-chat order placement.
- **Settings (`/settings`)**: Active Store UUID connection manager, backend URL inspection, and `/health` + `/health/db` diagnostics.

### Buyer Storefront
- **Catalogue (`/shop`)**: Responsive storefront displaying active demo-store products, live stock badges, category and search filters, price range filtering, and slide-over shopping cart drawer.
- **Checkout (`/shop/checkout`)**: Live pre-submit verification of product prices and stock levels, validation for buyer name, phone, optional email, and delivery address, plus idempotent order submission.
- **Order Confirmation (`/shop/orders/[orderNumber]`)**: Session-scoped confirmation receipt summarizing order number, status, items, and total amount.

---

## Detailed Buyer Order Workflow

### 1. Storefront Checkout (`/shop` → `/shop/checkout`)
1. The buyer browses active demo-store products on `/shop`, adds items to the client cart, and opens `/shop/checkout`.
2. Before rendering the summary, `/shop/checkout` re-fetches live product and inventory records (`GET /api/v1/products/{id}`, `GET /api/v1/inventory/product/{id}`) to ensure prices and availability are current.
3. The browser generates a UUID v4 `checkout_token` for the current cart + buyer payload signature and sends `POST /api/v1/storefront/checkout`.
4. On the backend (`backend/app/api/v1/storefront.py` + `orders.py`), inside a single database transaction:
   - Resolves the configured active demo store (`resolve_configured_demo_store`).
   - Checks idempotency via `CHK-{checkout_token.hex.upper()}`: repeating an identical payload returns HTTP `200` with the existing order; reusing the same `checkout_token` with a different cart or buyer details returns HTTP `409 Conflict`.
   - Upserts/matches the customer record by normalized phone/email within `store_id`.
   - Locks each product's `inventory` row (`SELECT ... FOR UPDATE`), verifies active status and sufficient `available_quantity`, deducts inventory, computes `unit_price` and `total_amount` strictly server-side from database `products.price`, creates the `orders` (`pending`) and `order_items` rows, and logs a confirmation message if an active conversation exists.
5. The frontend clears the cart, stores the confirmation in session state, and navigates to `/shop/orders/CHK-...`.
6. If a seller later transitions the order to `cancelled` in `/orders` (`PATCH /api/v1/orders/{order_id}`), the backend atomically restores deducted stock once (`stock_restored_at` guard).

### 2. WhatsApp Simulator Order Flow (`/channels`)
1. A buyer thread is opened or resumed via `POST /api/v1/simulator/whatsapp/conversations`.
2. Buyer messages (`POST .../messages`) query Gemini with a bounded 5-second timeout (`WHATSAPP_SIMULATOR_GEMINI_TIMEOUT_SECONDS=5.0`, `fail_fast=True`) and fall back immediately to deterministic catalog search or order tracking if Gemini is rate-limited, times out, or is unavailable.
3. Returned product cards include interactive **Check Stock** (`POST .../check-stock`) and **Confirm Order** (`POST .../confirm-order` with idempotent `checkout_token`) actions backed by the same transactional order/inventory engine.

---

## Seller Assistant Supported Queries & Fallback Behavior

The Seller AI Assistant (`POST /api/v1/assistant/seller/chat`) always attempts the configured LLM provider first (`run_assistant_turn`), bound strictly to `context = AssistantContext(store_id=demo_store.id, role="seller")` and read-only tools:

| Seller Intent | Read-Only Tool | Example Prompts |
| :--- | :--- | :--- |
| **Orders received today** | `get_todays_orders` | *"How many orders did I receive today?"*, *"Show today's orders"* |
| **Today's sales summary** | `get_sales_summary` | *"Give me today's sales summary."*, *"What is today's revenue?"* |
| **Low-stock products** | `get_low_stock_products` | *"Which products are low on stock?"*, *"Show low-stock products"* |

### Fallback & Error Distinction Rules
- **When fallback triggers**: When Gemini (or the selected provider) fails due to quota/rate limit (`429`, `AssistantProviderRateLimitError`), timeout (`504`/`408`, `AssistantProviderTimeoutError`), or temporary unavailability (`500`/`502`/`503`/network error, `AssistantProviderError`), [seller_fallback.py](file:///c:/Users/tarin/OneDrive/Desktop/KartAI-Commerce-Bridge/backend/app/assistant/seller_fallback.py) executes the matching read-only seller tool(s) against live PostgreSQL data scoped to `demo_store.id`.
- **No false LLM attribution**: Fallback responses set `assistant_mode: "tool_fallback"`, `provider: "database_fallback"`, `model: "deterministic-seller-tools"`, `fallback_reason`, a `"Database-backed fallback ..."` message header, and a visible amber **`Database-backed fallback`** badge in the chat UI.
- **Strict role isolation**: Buyer context is explicitly rejected (`AssistantPermissionError`) inside both `authorize_tool_call` and `run_seller_deterministic_fallback`. Cross-store requests (`store_id != demo_store.id`) return HTTP `403`.
- **Failure separation**:
  - Unsupported general prompts (not matching the 3 seller intents) still surface the upstream provider error (`429`, `502`, `504`) and log `AIActionLog.error_code = type(provider_exc).__name__`.
  - Configuration/auth/model-not-found errors (`AssistantConfigurationError` → `503`) and validation/permission errors (`422`/`403`/`404`) never fall back silently.
  - If the deterministic fallback itself fails, `AIActionLog` records `error_code = "fallback:<ExceptionName>"` (`mode=tool_fallback_failed`) and returns a `"Database-backed fallback ..."` error distinct from upstream provider errors.

---

## Database Architecture & Major Entities

All 11 tables live in PostgreSQL (managed by Alembic migration `backend/alembic/versions/1820723047b1_initial_schema.py`) with composite `(store_id, id)` foreign keys for multi-tenant isolation:

| Table | Purpose |
| :--- | :--- |
| `sellers` | Seller account metadata and active status |
| `stores` | Tenant boundary (`seller_id`, `slug`, `default_currency`, `timezone`, `is_active`) |
| `products` | Store catalog items (`sku`, `name`, `category`, `price`, `currency`, `is_active`) |
| `inventory` | One-to-one product stock tracking (`available_quantity`, `low_stock_threshold`) |
| `customers` | Store-scoped customer directory (`name`, normalized `phone`/`email`, `whatsapp_id`, `instagram_id`) |
| `orders` | Order headers (`order_number`, `status`, `total_amount`, `placed_at`, `stock_restored_at`) |
| `order_items` | Immutable line-item snapshots (`product_name`, `sku`, `unit_price`, `quantity`, `line_total`) |
| `channels` | Store channel records (`platform`: `whatsapp`/`instagram`, connection status) |
| `conversations` | Customer-channel conversation threads (`store_id`, `channel_id`, `customer_id`, `last_message_at`) |
| `messages` | Inbound/outbound conversation messages (`sender_type`, `body`, `payload_json`, `sent_at`) |
| `ai_action_logs` | Secret-free audit trail (`action_type`, `execution_status`, `result_summary`, `error_code`, `latency_ms`) |

---

## API Route Overview

All operational routes below exist in `backend/app/main.py` and `backend/app/api/v1/`:

### Service & Health
- `GET /` — Service metadata & discovery links
- `GET /health` — API liveness check
- `GET /health/db` — Live PostgreSQL `SELECT 1` connectivity check
- `GET /api/v1/demo-store` — Development-only configured demo store discovery (`ENABLE_DEMO_STORE=true` and `APP_ENV != "production"`)

### Core Commerce (`/api/v1`)
- **Products** (`/api/v1/products`):
  - `POST /api/v1/products`
  - `GET /api/v1/products` (`store_id`, `page`, `page_size`, `search`, `category`, `is_active`)
  - `GET /api/v1/products/{product_id}`
  - `PATCH /api/v1/products/{product_id}`
  - `DELETE /api/v1/products/{product_id}` (soft deactivation)
- **Inventory** (`/api/v1/inventory`):
  - `POST /api/v1/inventory`
  - `GET /api/v1/inventory` (`store_id`, `stock_status`, `low_stock_only`, `product_id`, pagination)
  - `GET /api/v1/inventory/product/{product_id}`
  - `GET /api/v1/inventory/{inventory_id}`
  - `PATCH /api/v1/inventory/{inventory_id}` (`available_quantity` or atomic `quantity_delta`, `low_stock_threshold`)
- **Orders** (`/api/v1/orders`):
  - `POST /api/v1/orders`
  - `GET /api/v1/orders` (`store_id`, `status`, `search`, `customer_id`, `channel_id`, pagination)
  - `GET /api/v1/orders/{order_id}`
  - `GET /api/v1/orders/{order_id}/items`
  - `PATCH /api/v1/orders/{order_id}` (validated status transitions & single stock restoration on cancel)
- **Customers** (`/api/v1/customers`):
  - `POST /api/v1/customers`
  - `GET /api/v1/customers` (`store_id`, `search`, `name`, `phone`, `email`, pagination)
  - `GET /api/v1/customers/{customer_id}`
  - `PATCH /api/v1/customers/{customer_id}`
  - `DELETE /api/v1/customers/{customer_id}` (returns `409 Conflict` to preserve historical integrity)

### Storefront, AI Assistant & WhatsApp Simulator (`/api/v1`)
- **Storefront**:
  - `POST /api/v1/storefront/checkout` — Idempotent demo-store checkout
- **Seller AI Assistant**:
  - `POST /api/v1/assistant/seller/chat` — Demo-store seller chat with Gemini + deterministic fallback
- **WhatsApp Simulator**:
  - `GET /api/v1/simulator/whatsapp/conversations`
  - `POST /api/v1/simulator/whatsapp/conversations`
  - `GET /api/v1/simulator/whatsapp/conversations/{conversation_id}`
  - `POST /api/v1/simulator/whatsapp/conversations/{conversation_id}/messages`
  - `POST /api/v1/simulator/whatsapp/conversations/{conversation_id}/check-stock`
  - `POST /api/v1/simulator/whatsapp/conversations/{conversation_id}/confirm-order`

---

## Local Installation & Setup

### Prerequisites
- **Python**: `3.10+`
- **Node.js**: `20+` and **npm**
- **PostgreSQL**: Supabase PostgreSQL (or PostgreSQL 14+ reachable with `sslmode=require`)

### 1. Clone & Install Dependencies

**Windows (PowerShell):**
```powershell
git clone https://github.com/Tarini-Ag/KartAI-Commerce-Bridge.git
cd KartAI-Commerce-Bridge

# Backend virtual environment
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# Frontend dependencies
cd ..\frontend
npm.cmd install
```

**macOS / Linux:**
```bash
git clone https://github.com/Tarini-Ag/KartAI-Commerce-Bridge.git
cd KartAI-Commerce-Bridge

cd backend
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt

cd ../frontend
npm install
```

> **Windows Note (Psycopg 3 + Smart App Control):** If Windows Application Control blocks the unsigned `psycopg_binary` DLL when running Python commands, install the signed PostgreSQL/psqlODBC `libpq.dll` (for example `C:\Program Files\psqlODBC\1800\bin`) and set `PSYCOPG_IMPL=python` with that `bin` directory prepended to `PATH` in your shell before running Alembic, seed scripts, Uvicorn, or `pytest`.

---

## Environment Variable Configuration

Copy the tracked example files to local `.env` / `.env.local` files (both are gitignored; never commit real credentials):

- **Backend**: Copy `backend/.env.example` → `backend/.env`
  - `CORS_ORIGINS`: Comma-separated allowed origins (defaults to `http://localhost:3000,http://127.0.0.1:3000`)
  - `HOST` / `PORT`: Backend bind host/port (`127.0.0.1:8000`)
  - `DATABASE_URL`: PostgreSQL connection string (`postgresql://USER:PASSWORD@HOST:5432/postgres?sslmode=require`)
  - `APP_ENV`: `development` (demo store, assistant, storefront, and simulator routes return `404` when `production`)
  - `ENABLE_DEMO_STORE` & `DEMO_STORE_ID`: Set automatically by `seed_demo_store.py --configure-env`
  - `ASSISTANT_PROVIDER`: `gemini` or `openai`
  - `GEMINI_API_KEY`, `GEMINI_MODEL` (`gemini-3.8-flash`), `GEMINI_TIMEOUT_SECONDS` (`30.0`)
  - `WHATSAPP_SIMULATOR_GEMINI_TIMEOUT_SECONDS`: Bounded simulator timeout (`5.0`)
  - `OPENAI_API_KEY`, `OPENAI_MODEL` (`gpt-6-luna`), optional `OPENAI_TIMEOUT_SECONDS`
- **Frontend**: Copy `frontend/.env.example` → `frontend/.env.local` (optional; defaults to `http://127.0.0.1:8000`)
  - `NEXT_PUBLIC_API_URL=http://127.0.0.1:8000`
  - `NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000`
  - Optional `NEXT_PUBLIC_STORE_ID` to pre-bind a store UUID

---

## Database Migration & Demo Catalogue Seeding

Run Alembic migrations and the two idempotent development seed scripts from `backend/`:

```powershell
cd backend

# Optional on Windows if Application Control blocks psycopg_binary:
$env:PATH = "C:\Program Files\psqlODBC\1800\bin;$env:PATH"
$env:PSYCOPG_IMPL = "python"

# 1. Apply PostgreSQL schema (11 tables)
.\.venv\Scripts\python.exe -m alembic upgrade head

# 2. Seed KartAI Demo Seller & KartAI Demo Store and write DEMO_STORE_ID to backend/.env
.\.venv\Scripts\python.exe scripts\seed_demo_store.py --configure-env

# 3. Idempotently seed 16 Indian e-commerce products + inventory (add --reset-stock to restore default stock)
.\.venv\Scripts\python.exe scripts\seed_demo_catalogue.py
```

---

## Running Backend & Frontend

**Terminal 1 — FastAPI Backend (`http://127.0.0.1:8000`):**
```powershell
cd backend
$env:PATH = "C:\Program Files\psqlODBC\1800\bin;$env:PATH"
$env:PSYCOPG_IMPL = "python"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

**Terminal 2 — Next.js Frontend (`http://localhost:3000` or `http://127.0.0.1:3000`):**
```powershell
cd frontend
npm.cmd run dev
```

For a production build and start on Windows:
```powershell
cd frontend
.\node_modules\.bin\next.cmd build --webpack
npm.cmd run start
```

---

## Testing & Verification

### Backend (`pytest`)
```powershell
cd backend
$env:PATH = "C:\Program Files\psqlODBC\1800\bin;$env:PATH"
$env:PSYCOPG_IMPL = "python"
.\.venv\Scripts\python.exe -m pytest -q
```
Verified result: **`97 passed`** across API integration tests (`products`, `inventory`, `orders`, `customers`, `demo-store`, `storefront_checkout`, `assistant_seller_chat`, `whatsapp_simulator`) and assistant tool/provider unit tests (`assistant_tools`, `assistant_service`, `gemini_provider`).

### Frontend (`TypeScript`, `ESLint`, `Next.js Build`)
```powershell
cd frontend
.\node_modules\.bin\tsc.cmd --noEmit
npm.cmd run lint
.\node_modules\.bin\next.cmd build --webpack
```
Verified results: `tsc --noEmit` (`0` errors), `eslint` (`0` errors), and `next build --webpack` (`14/14` routes built).

---

## Demo Walkthrough

1. Open `http://localhost:3000/` — `StoreProvider` probes `/health`, `/health/db`, and `/api/v1/demo-store`, auto-connects **KartAI Demo Store**, and displays live metrics, recent orders, and low-stock alerts.
2. Browse **Products** (`/products`) and **Inventory** (`/inventory`) to inspect the 16 seeded Indian e-commerce SKUs and 3 intentional low-stock alerts (`Ajrakh Handblock Modal Stole`, `Handmade Silver Drop Earrings`, `Lucknowi Chikankari Pastel Kurta`).
3. Open **Shop** (`/shop`), add an item to the cart, proceed to `/shop/checkout`, submit buyer details, observe the confirmation page (`/shop/orders/CHK-...`), then inspect the new `Pending` order in `/orders` and cancel it to watch stock restore automatically.
4. Open **AI Assistant** (`/assistant`) and click the starter prompts (*"How many orders did I receive today?"*, *"Give me today's sales summary."*, *"Which products are low on stock?"*). When Gemini is available it responds directly; when Gemini quota is exhausted (`429`), times out (`504`), or is unavailable (`5xx`), the **`Database-backed fallback`** answers from live database results.
5. Open **Channels** (`/channels`), open or start a buyer chat in the WhatsApp Simulator, ask `"Show me silver earrings under 500."`, run **Check Stock**, and confirm an order in-thread.

---

## Project Limitations & Future Scope

- **WhatsApp Simulator Only**: The `/channels` interface and `/api/v1/simulator/whatsapp/*` endpoints simulate WhatsApp commerce locally inside PostgreSQL. Meta WhatsApp Cloud API webhooks, outbound WhatsApp message delivery, and Instagram messaging webhooks are **not** operational in this release.
- **LLM Provider & Fallback Scope**: Gemini is an optional live provider. When Gemini is unavailable or hits free-tier limits, deterministic database-backed fallback covers supported seller operational questions (`get_todays_orders`, `get_sales_summary`, `get_low_stock_products`) and supported buyer catalog search / order-tracking queries—general open-ended chat queries require a working LLM provider key and quota.
- **Demo Mode Scoping**: Storefront, Seller Assistant, WhatsApp Simulator, and Demo Store discovery are restricted to the single server-configured demo store (`APP_ENV != "production"` and `ENABLE_DEMO_STORE=true`) pending full seller authentication.
- **Future Scope**: Live Meta WhatsApp & Instagram webhooks, seller authentication/RBAC, payment gateway integration, and **Tanu** voice commerce integration (not yet implemented).

---

## Team Credits (Team 01-Encoder)

- **Tarini Agarwal** — Team Lead
- **Daksh Tekwani** — Team Member
