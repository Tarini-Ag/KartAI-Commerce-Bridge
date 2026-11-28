# KartAI Commerce Bridge — Seller Dashboard Frontend

Next.js 16 (App Router) + React 19 + TypeScript + Tailwind CSS v4 frontend for the **KartAI Commerce Bridge** seller operations dashboard.

## Routes

- `/` — Store overview metrics, daily sales chart, recent orders, and low-stock watchlist
- `/products` — Store product catalog (search, category/active filters, create, edit, soft-deactivate, details)
- `/inventory` — Stock tracking (`in_stock` / `low_stock` / `out_of_stock`), filters, quick steppers, adjustments, and stock initialization
- `/orders` — Order listing, line items, customer context, payment/order status, notes, and validated status transitions
- `/customers` — Customer directory search, create/edit with phone/email normalization, channel identifiers, and order history
- `/assistant` — Stage 1 readiness placeholder for AI Assistant
- `/channels` — Stage 1 readiness placeholder for WhatsApp & Instagram connectors
- `/settings` — Store UUID context management, API base URL, and live FastAPI + PostgreSQL diagnostics

## Environment Configuration

Copy [`.env.example`](.env.example) to `.env.local` if you need to override the backend URL:

```env
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
```

`src/lib/api.ts` reads `NEXT_PUBLIC_API_URL` (falling back to `NEXT_PUBLIC_API_BASE_URL` and then `http://127.0.0.1:8000`). Store scope is resolved automatically in local development via `GET /api/v1/demo-store` when enabled on the backend, or configured via the **Connect Store** modal / `/settings`.

## Development Commands

Use `npm.cmd` in Windows PowerShell if `.ps1` execution policy blocks `npm`.

```powershell
npm.cmd install
npm.cmd run dev
```

Open [http://localhost:3000](http://localhost:3000).

## Quality Checks

```powershell
.\node_modules\.bin\tsc.cmd --noEmit
npm.cmd run lint
npm.cmd run build
```
