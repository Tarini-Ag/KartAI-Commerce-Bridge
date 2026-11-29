# KartAI Commerce Bridge — Frontend

Next.js 16 (App Router) + React 19 + TypeScript + Tailwind CSS v4 frontend for the **KartAI Commerce Bridge** seller operations dashboard, AI copilot, WhatsApp commerce simulator, and buyer storefront.

## Available Routes

### Seller Dashboard Routes
- `/` — **Store Overview**: Live KPIs, realized vs. pending revenue summary, daily sales chart, top-selling products, recent orders, and low-stock watchlist
- `/products` — **Products**: Search, category and active-status filters, create, edit, soft-deactivate, and product detail inspection
- `/inventory` — **Inventory**: Stock status tracking (`in_stock`, `low_stock`, `out_of_stock`), filters, quick `-1`/`+1` steppers, atomic stock adjustments, and inventory initialization
- `/orders` — **Orders**: Filter by status, order-number search, line items, customer metadata, notes, and validated order transitions (including single stock restoration on cancel)
- `/customers` — **Customers**: Customer directory search, create/edit with phone/email normalization, WhatsApp/Instagram handles, and order history
- `/assistant` — **Seller AI Assistant**: Seller copilot scoped to the demo store with tool traces and visible **`Database-backed fallback`** indicator when fallback responds
- `/channels` — **WhatsApp Simulator**: Demo-mode WhatsApp conversation simulator with live product cards, stock checks, and idempotent order confirmation (does not send external WhatsApp messages)
- `/settings` — **Settings**: Store UUID context management, backend API URL inspection, and `/health` + `/health/db` diagnostics

### Buyer Storefront Routes
- `/shop` — **Storefront Catalogue**: Active demo-store product grid, search, category/price filters, stock badges, and slide-over cart drawer
- `/shop/checkout` — **Checkout**: Live pre-submit price/stock verification, buyer form validation, and idempotent `checkout_token` submission
- `/shop/orders/[orderNumber]` — **Order Confirmation**: Session-scoped confirmation receipt for newly placed orders

## Environment Configuration

Copy [`.env.example`](.env.example) to `.env.local` if you need to override defaults (`.env.local` is gitignored):

```env
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000
```

- `NEXT_PUBLIC_API_URL` (falling back to `NEXT_PUBLIC_API_BASE_URL`, then `http://127.0.0.1:8000`) is read in `src/lib/api.ts`.
- Optional `NEXT_PUBLIC_STORE_ID` can pre-configure a store UUID if `localStorage` is empty.

## API Connection & Store Resolution Behavior

- **Allowed Dev Origins**: `next.config.ts` sets `allowedDevOrigins: ["127.0.0.1", "localhost"]` so client hydration and dev assets work on both `http://localhost:3000` and `http://127.0.0.1:3000`, matching backend `CORS_ORIGINS`.
- **Seller Store Scope (`StoreProvider`)**:
  - Persists the selected store UUID under `localStorage["kartai.store_id"]` (and remembers explicit disconnects under `kartai.demo_disconnected`).
  - On load and `Recheck`, probes `GET /health`, `GET /health/db`, and `GET /api/v1/demo-store`, automatically connecting the local demo store when enabled and not explicitly disconnected.
  - When no store is connected and the backend is offline, `StoreRequiredCard` surfaces the connection error with a **Retry** action.
- **Buyer Storefront Scope (`StorefrontProvider`)**:
  - Resolves the active store exclusively from `GET /api/v1/demo-store` and persists cart state in `localStorage`.

## Setup & Development Commands

> On Windows PowerShell, use `npm.cmd` and `.\node_modules\.bin\*.cmd` if `.ps1` execution policy blocks `npm` or `npx`.

```powershell
npm.cmd install
npm.cmd run dev
```

Open [http://localhost:3000](http://localhost:3000) (or [http://127.0.0.1:3000](http://127.0.0.1:3000)).

## Verification & Production Build

```powershell
.\node_modules\.bin\tsc.cmd --noEmit
npm.cmd run lint
.\node_modules\.bin\next.cmd build --webpack
npm.cmd run start
```

> Note: On this Windows environment, `next.cmd build --webpack` is used instead of Turbopack production builds.
