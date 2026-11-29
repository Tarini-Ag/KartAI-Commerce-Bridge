# KartAI Commerce Bridge

<p align="center">
  <strong>Live Demo:</strong>
  <a href="https://kart-ai-commerce-bridge-8muw.vercel.app/">https://kart-ai-commerce-bridge-8muw.vercel.app/</a>
</p>

<p align="center">
  <strong>INSTAGRAM API INTEGRATION IS IMPLEMENTED AND CONNECTED.</strong>
  <br />
  Live Instagram DM integration and the related commerce workflow are part of the project.
</p>

<p align="center">
  <a href="https://drive.google.com/drive/folders/1OB8woyvJ4hjQSWWSF-Imje7dEqvDJ7fw"><strong>Presentation (PPT) and Demo Video — Google Drive</strong></a>
</p>

**Team:** 01-Encoder  
**Project:** KartAI Commerce Bridge  
**Repository:** [Tarini-Ag/KartAI-Commerce-Bridge](https://github.com/Tarini-Ag/KartAI-Commerce-Bridge)

---

## Project Overview

KartAI Commerce Bridge is an AI-assisted commerce operations platform designed to help small and growing businesses manage products, inventory, orders, customers, and customer conversations from one connected workspace. It combines a Next.js seller dashboard and buyer storefront with a FastAPI backend and Supabase PostgreSQL database. Instagram messaging integration connects conversational interactions with the commerce workflow. The project also includes a WhatsApp-style simulator for demonstrating chat-based commerce without sending real WhatsApp messages through Meta's WhatsApp Cloud API.

## The Problem

Small sellers often manage product catalogues, stock levels, orders, and customer questions across disconnected tools. This creates repetitive work, delayed responses, inconsistent inventory, and difficulty tracking orders that originate from social conversations.

## Our Solution

KartAI brings core store operations into one system and adds AI-assisted, conversational workflows. Sellers can manage their store through a dashboard, buyers can browse and place orders through a storefront, and Instagram DM integration supports social-commerce interactions. AI assistance helps with routine seller questions and can fall back to database-backed responses for supported tasks when the language-model provider is unavailable.

## Demo Resources

The Google Drive folder contains the project presentation and recorded walkthrough:

- [Open the PPT and Demo Video folder](https://drive.google.com/drive/folders/1OB8woyvJ4hjQSWWSF-Imje7dEqvDJ7fw)
- `01-Encoder (PPT).pdf` — project presentation
- `Kart AI Bridge.mp4` — product demonstration video
- `Kart AI Bridge GitHub and Deployment Link..docx` — repository and deployment references

## Live Deployment

| Component | URL |
| --- | --- |
| **Frontend** | [KartAI Commerce Bridge](https://kart-ai-commerce-bridge-8muw.vercel.app/) |
| **Backend API** | [FastAPI service](https://kart-ai-commerce-bridge.vercel.app/) |
| **API documentation** | [Swagger UI](https://kart-ai-commerce-bridge.vercel.app/docs) |
| **Backend health** | [GET /health](https://kart-ai-commerce-bridge.vercel.app/health) |
| **Database health** | [GET /health/db](https://kart-ai-commerce-bridge.vercel.app/health/db) |

The backend health endpoint and database health endpoint have returned successful responses in deployment checks. The production demo-store discovery endpoint is environment-gated and may return `404` when `APP_ENV=production`; this does not mean the general API or database is offline. If the dashboard cannot restore its store automatically, use the store connection option in the application with the configured store UUID. Do not assume every interactive workflow is available solely because the health checks pass; verify the specific workflow in the live demo.

---

## Key Features

### Seller Operations Dashboard

- Store overview with order, sales, product, and inventory indicators.
- Product catalogue management, including create, update, search, filtering, and soft deactivation.
- Inventory tracking, low-stock indicators, and stock adjustments.
- Order list, order details, status transitions, and customer associations.
- Customer directory and customer order history.
- Store connection settings and backend/database health checks.

### Buyer Storefront and Checkout

- Public storefront catalogue with category/search and stock information.
- Cart and checkout flow with buyer contact and delivery details.
- Server-side price and stock validation before order creation.
- Idempotent checkout handling to reduce duplicate orders.
- Transactional inventory deduction and stock restoration when an eligible order is cancelled.

### Instagram Messaging Integration

- Instagram API integration is implemented and connected.
- Supports the project's live Instagram DM commerce workflow.
- Backend integration includes webhook handling and automated response configuration.
- Instagram credentials and webhook settings are supplied through backend environment variables; secrets must never be committed to the repository.

### AI Seller Assistant

- Natural-language assistance for supported seller operations, such as today's orders, sales summaries, and low-stock products.
- Google Gemini integration for AI-generated responses.
- Deterministic, database-backed fallback for supported intents when the model provider is rate-limited, times out, or is temporarily unavailable.
- Responses identify when the database-backed fallback is being used rather than presenting it as an LLM response.

### WhatsApp-Style Commerce Simulator

- Interactive chat simulator for product discovery, stock checks, order tracking, and in-chat order confirmation.
- Uses the same catalogue, inventory, and order services as the rest of the application.
- **This is a simulator only. It does not send real WhatsApp messages through Meta WhatsApp Cloud API.**

---

## Architecture

```mermaid
flowchart TD
    Seller[Seller] --> FE[Next.js Dashboard]
    Buyer[Buyer] --> FE
    Instagram[Instagram DMs] <--> Meta[Instagram Platform / Webhooks]
    Meta <--> API[FastAPI Backend]
    FE -->|REST API| API
    API --> DB[(Supabase PostgreSQL)]
    API <--> Gemini[Google Gemini]
    API --> Fallback[Database-backed AI fallback]
    Simulator[WhatsApp-style Simulator UI] --> FE
    FE --> API
```

### Main Components

| Layer | Technology | Responsibility |
| --- | --- | --- |
| Frontend | Next.js App Router, React, TypeScript | Seller dashboard, buyer storefront, chat and integration screens |
| Backend | Python, FastAPI, Pydantic | REST APIs, business rules, integration webhooks and service orchestration |
| ORM and migrations | SQLAlchemy, Alembic | Database access and schema management |
| Database | Supabase PostgreSQL | Stores, products, inventory, customers, orders, conversations and audit data |
| AI | Google Gemini | Natural-language assistant responses for supported workflows |
| Fallback | SQLAlchemy/database-backed tools | Reliable responses for supported operational intents when AI is unavailable |
| Hosting | Vercel | Frontend and deployed backend endpoints |

---

## Technology Stack

- **Frontend:** Next.js, React, TypeScript, Tailwind CSS
- **Backend:** Python 3.10+, FastAPI, Uvicorn, Pydantic
- **Database:** Supabase PostgreSQL
- **ORM / migrations:** SQLAlchemy 2.x, Alembic, Psycopg
- **AI:** Google Gemini (`google-genai`); optional OpenAI adapter where configured
- **Testing and quality:** pytest, FastAPI TestClient, ESLint, TypeScript compiler
- **Deployment:** Vercel

---

## Repository Structure

```text
KartAI-Commerce-Bridge/
├── backend/
│   ├── app/
│   │   ├── api/              # API routers and endpoints
│   │   ├── models/           # SQLAlchemy models
│   │   ├── schemas/          # Pydantic schemas
│   │   ├── services/         # Business logic and integrations
│   │   └── main.py           # FastAPI application entry point
│   ├── alembic/              # Database migrations
│   ├── scripts/              # Demo-store and catalogue seed scripts
│   ├── tests/                # Backend tests
│   ├── .env.example          # Backend environment-variable template
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── app/              # Next.js routes
│   │   ├── components/       # Dashboard and storefront components
│   │   └── lib/               # API client and shared utilities
│   └── package.json
├── render.yaml               # Optional Render Blueprint configuration
└── README.md
```

---

## Run Locally

### Prerequisites

- Python 3.10 or newer
- Node.js 20 or newer and npm
- A PostgreSQL database (Supabase PostgreSQL is supported)
- API credentials for any external AI or Instagram integration you intend to run locally

### 1. Clone the repository

```bash
git clone https://github.com/Tarini-Ag/KartAI-Commerce-Bridge.git
cd KartAI-Commerce-Bridge
```

### 2. Install backend dependencies

**Windows (PowerShell):**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

**macOS / Linux:**

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### 3. Configure backend environment

Copy `backend/.env.example` to `backend/.env` and fill in the values for your own environment. At minimum, configure the database connection and the required application settings.

Example variable names (values are intentionally omitted):

```dotenv
APP_ENV=development
DATABASE_URL=
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
ENABLE_DEMO_STORE=true
DEMO_STORE_ID=
ASSISTANT_PROVIDER=gemini
GEMINI_API_KEY=
INSTAGRAM_WEBHOOK_ENABLED=true
INSTAGRAM_AUTO_REPLY_ENABLED=true
INSTAGRAM_APP_SECRET=
INSTAGRAM_WEBHOOK_VERIFY_TOKEN=
INSTAGRAM_ACCESS_TOKEN=
INSTAGRAM_BUSINESS_ACCOUNT_ID=
INSTAGRAM_STORE_ID=
```

Use the exact variable names and defaults in `backend/.env.example` as the source of truth. Some features require additional provider-specific settings. Never commit `.env`, access tokens, app secrets, database passwords, or webhook verification tokens.

### 4. Set up the database

From the `backend/` directory, activate the virtual environment and run:

```bash
alembic upgrade head
```

If you are creating a fresh development database, use the repository's seed scripts to create the demo seller/store and sample catalogue. Check each script's `--help` output before running it; catalogue seeding should only be performed against a database where you intend to add demo data.

### 5. Start the backend

From `backend/`:

```bash
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

The API will be available at `http://127.0.0.1:8000`. Interactive API documentation is available at `http://127.0.0.1:8000/docs`.

### 6. Install and start the frontend

Open a second terminal:

```bash
cd frontend
npm install
```

Create `frontend/.env.local` using the following local values:

```dotenv
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
```

Then start the development server:

```bash
npm run dev
```

Open `http://localhost:3000`.

---

## Deployment Configuration

The currently published frontend and backend use separate Vercel project deployments.

### Frontend environment variables

Configure these in the **frontend Vercel project**:

```dotenv
NEXT_PUBLIC_API_URL=https://kart-ai-commerce-bridge.vercel.app
NEXT_PUBLIC_API_BASE_URL=https://kart-ai-commerce-bridge.vercel.app
```

### Backend environment variables

Configure these in the **backend Vercel project** using the backend environment template and the values for your own services. Common variables include:

- `DATABASE_URL`
- `CORS_ORIGINS`
- `CORS_ORIGIN_REGEX` (if preview deployments need to be allowed)
- `APP_ENV`
- `ENABLE_DEMO_STORE`
- `DEMO_STORE_ID`
- AI provider credentials
- Instagram webhook and messaging credentials

Do not put backend secrets in frontend environment variables. Variables prefixed with `NEXT_PUBLIC_` are embedded into client-side code and must be treated as public.

### Production demo-store note

The `GET /api/v1/demo-store` discovery endpoint is environment-gated in the backend and is documented as unavailable when `APP_ENV=production`. Therefore, a successful `/health` or `/health/db` response does not guarantee that automatic demo-store discovery will work. To use this endpoint in production, the route's environment guard must be reviewed and changed deliberately with appropriate access restrictions. Do not switch the public backend to development mode as a workaround.

---

## API Overview

The backend exposes service health and store-scoped commerce APIs. The exact routes and request schemas are documented in the deployed [Swagger UI](https://kart-ai-commerce-bridge.vercel.app/docs).

Common API groups include:

- **Health:** `/health`, `/health/db`
- **Products:** `/api/v1/products`
- **Inventory:** `/api/v1/inventory`
- **Orders:** `/api/v1/orders`
- **Customers:** `/api/v1/customers`
- **Storefront checkout:** `/api/v1/storefront/checkout`
- **Seller AI assistant:** `/api/v1/assistant/seller/chat`
- **WhatsApp-style simulator:** `/api/v1/simulator/whatsapp/*`
- **Instagram integration:** webhook and messaging routes configured in the backend integration module

Use `/docs` for the currently registered routes and schemas; route availability can vary with environment configuration.

---

## Testing and Build Checks

### Backend

From `backend/` with the virtual environment activated:

```bash
python -m pytest -q
```

### Frontend

From `frontend/`:

```bash
npx tsc --noEmit
npm run lint
npm run build
```

The production build and TypeScript check were verified during the deployment preparation. Run the commands above again after making local changes or changing dependencies.

---

## Demo Walkthrough

1. Open the [live dashboard](https://kart-ai-commerce-bridge-8muw.vercel.app/).
2. Connect or restore the configured store using the store connection control if automatic store discovery is unavailable in the production environment.
3. Explore **Products**, **Inventory**, **Orders**, and **Customers** to see the core seller workflows.
4. Open the buyer storefront and test product browsing, cart, and checkout if the configured demo-store workflow is enabled in the deployment.
5. Open **Instagram DM** to demonstrate the implemented Instagram messaging integration using the connected Instagram account.
6. Open **AI Assistant** to try supported seller queries, such as today's orders, sales summary, and low-stock products.
7. Open **Channels** to demonstrate the WhatsApp-style simulator. This is an in-app simulation, not a live WhatsApp Cloud API connection.

For the recorded walkthrough and presentation, use the [Google Drive demo folder](https://drive.google.com/drive/folders/1OB8woyvJ4hjQSWWSF-Imje7dEqvDJ7fw).

---

## Security Notes

- Keep `.env`, `.env.local`, tokens, API keys, database credentials, and Meta app secrets out of Git.
- Use server-side environment variables for backend-only credentials.
- Treat all `NEXT_PUBLIC_` variables as public.
- Restrict CORS to the frontend origins that should access the API.
- Keep store-scoped access controls enabled for operational APIs.
- Do not expose development-only routes by setting the production service to development mode.

---

## Team — 01-Encoder

- **Tarini Agarwal** — Team Lead
- **Daksh Tekwani** — Team Member

---

## Links

- **Live Demo:** https://kart-ai-commerce-bridge-8muw.vercel.app/
- **GitHub Repository:** https://github.com/Tarini-Ag/KartAI-Commerce-Bridge
- **Presentation and Demo Video:** https://drive.google.com/drive/folders/1OB8woyvJ4hjQSWWSF-Imje7dEqvDJ7fw
- **Backend API Docs:** https://kart-ai-commerce-bridge.vercel.app/docs
