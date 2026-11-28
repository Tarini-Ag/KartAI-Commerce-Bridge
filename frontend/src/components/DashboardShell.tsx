"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AutomationIcon,
  CatalogIcon,
  ChannelsIcon,
  CloseIcon,
  LayoutDashboardIcon,
  MenuIcon,
  OrdersIcon,
  RefreshIcon,
  SettingsIcon,
} from "./Icons";

type SectionId =
  | "overview"
  | "channels"
  | "orders"
  | "catalog"
  | "automation"
  | "settings";

interface NavItem {
  id: SectionId;
  label: string;
  badge?: string;
  description: string;
  icon: React.ComponentType<{ className?: string }>;
}

const NAV_ITEMS: NavItem[] = [
  {
    id: "overview",
    label: "Overview",
    description: "Control plane status, service health, and Step 1 readiness.",
    icon: LayoutDashboardIcon,
  },
  {
    id: "channels",
    label: "Channels",
    badge: "Soon",
    description:
      "WhatsApp and Instagram channel connectors will be added in upcoming steps.",
    icon: ChannelsIcon,
  },
  {
    id: "orders",
    label: "Orders",
    badge: "Soon",
    description:
      "Unified conversational order ingestion and fulfillment tracking.",
    icon: OrdersIcon,
  },
  {
    id: "catalog",
    label: "Catalog",
    badge: "Soon",
    description:
      "Product inventory sync and commerce bridge SKU mapping.",
    icon: CatalogIcon,
  },
  {
    id: "automation",
    label: "AI & Workflows",
    badge: "Soon",
    description:
      "AI routing and Tanu assistant orchestration are deferred past Step 1.",
    icon: AutomationIcon,
  },
  {
    id: "settings",
    label: "Settings",
    description:
      "Environment configuration and API bridge connectivity settings.",
    icon: SettingsIcon,
  },
];

interface HealthPayload {
  status: string;
  service: string;
  version: string;
  timestamp: string;
}

type HealthState =
  | { kind: "checking" }
  | { kind: "online"; payload: HealthPayload; latencyMs: number }
  | { kind: "offline"; message: string };

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL?.replace(/\/+$/, "") ||
  "http://127.0.0.1:8000";

const FOUNDATION_MODULES = [
  {
    module: "Next.js Dashboard Shell",
    owner: "Frontend",
    status: "Active",
    notes: "App Router + TypeScript + Tailwind dark SaaS layout",
  },
  {
    module: "FastAPI Health Service",
    owner: "Backend",
    status: "Active",
    notes: "GET /health endpoint with CORS configured",
  },
  {
    module: "Database Integration",
    owner: "Backend",
    status: "Deferred",
    notes: "Excluded from Step 1 scope",
  },
  {
    module: "AI & Tanu Orchestration",
    owner: "AI Engine",
    status: "Deferred",
    notes: "Excluded from Step 1 scope",
  },
  {
    module: "WhatsApp & Instagram Bridges",
    owner: "Channels",
    status: "Deferred",
    notes: "Excluded from Step 1 scope",
  },
];

const fetchHealthStatus = async (
  signal?: AbortSignal
): Promise<HealthState> => {
  const started = performance.now();
  try {
    const response = await fetch(`${API_BASE_URL}/health`, {
      method: "GET",
      cache: "no-store",
      signal,
    });
    if (!response.ok) {
      throw new Error(`HTTP ${response.status}`);
    }
    const payload = (await response.json()) as HealthPayload;
    const latencyMs = Math.round(performance.now() - started);
    return { kind: "online", payload, latencyMs };
  } catch (error) {
    const message =
      error instanceof Error ? error.message : "Unable to reach backend";
    return { kind: "offline", message };
  }
};

export function DashboardShell() {
  const [activeSection, setActiveSection] = useState<SectionId>("overview");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [health, setHealth] = useState<HealthState>({ kind: "checking" });

  const dialogRef = useRef<HTMLDialogElement>(null);
  const drawerSheetRef = useRef<HTMLElement>(null);

  const checkHealth = useCallback(async () => {
    setHealth({ kind: "checking" });
    const nextState = await fetchHealthStatus();
    setHealth(nextState);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void fetchHealthStatus(controller.signal).then((nextState) => {
      if (!controller.signal.aborted) {
        setHealth(nextState);
      }
    });
    return () => {
      controller.abort();
    };
  }, []);

  const openDrawer = useCallback(() => {
    const dialog = dialogRef.current;
    if (!dialog || dialog.open) return;
    dialog.showModal();
    setDrawerOpen(true);
  }, []);

  const closeDrawer = useCallback(() => {
    const dialog = dialogRef.current;
    if (dialog?.open) {
      dialog.close();
    }
    setDrawerOpen(false);
  }, []);

  const handleSelectSection = useCallback(
    (id: SectionId) => {
      setActiveSection(id);
      closeDrawer();
    },
    [closeDrawer]
  );

  const activeMeta =
    NAV_ITEMS.find((item) => item.id === activeSection) ?? NAV_ITEMS[0];

  const renderNavContent = (navLabel: string) => (
    <div className="flex h-full flex-col justify-between gap-6 p-4">
      <div className="flex flex-col gap-6 min-w-0">
        <div className="flex items-center gap-3 px-2 pt-1">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-sky-500/15 ring-1 ring-sky-400/30 text-sky-400 font-mono text-sm font-semibold">
            KA
          </div>
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold tracking-tight text-slate-100">
              KartAI Bridge
            </p>
            <p className="truncate text-xs text-slate-400">
              Commerce Control Plane
            </p>
          </div>
        </div>

        <nav aria-label={navLabel}>
          <ul className="flex flex-col gap-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const isActive = item.id === activeSection;
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    onClick={() => handleSelectSection(item.id)}
                    aria-current={isActive ? "page" : undefined}
                    className={`flex min-h-10 w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-left text-sm font-medium transition-colors ${
                      isActive
                        ? "bg-sky-500/15 text-sky-300 ring-1 ring-sky-500/30"
                        : "text-slate-300 hover:bg-slate-800/70 hover:text-slate-100"
                    }`}
                  >
                    <span className="flex min-w-0 items-center gap-3">
                      <Icon className="h-4 w-4 shrink-0" />
                      <span className="truncate">{item.label}</span>
                    </span>
                    {item.badge ? (
                      <span className="shrink-0 rounded-full bg-slate-800 px-2 py-0.5 text-[11px] font-medium text-slate-400 ring-1 ring-slate-700/80">
                        {item.badge}
                      </span>
                    ) : null}
                  </button>
                </li>
              );
            })}
          </ul>
        </nav>
      </div>

      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-medium text-slate-400">
            Foundation Phase
          </span>
          <span className="rounded-full bg-sky-500/15 px-2 py-0.5 text-[11px] font-medium text-sky-300 ring-1 ring-sky-500/30">
            Step 1
          </span>
        </div>
        <p className="mt-2 text-xs leading-relaxed text-slate-400">
          Core UI shell &amp; FastAPI health bridge active. Integrations come in
          Step 2+.
        </p>
      </div>
    </div>
  );

  return (
    <div className="min-h-dvh w-full lg:grid lg:grid-cols-[260px_minmax(0,1fr)]">
      <a href="#dashboard-heading" className="skip-link visually-hidden">
        Skip to main content
      </a>

      {/* Desktop persistent sidebar */}
      <aside className="hidden lg:block border-e border-slate-800/90 bg-[#0b0f18]">
        <div className="sticky top-0 h-dvh sidebar-scroll">
          {renderNavContent("Primary")}
        </div>
      </aside>

      {/* Mobile modal navigation drawer */}
      <dialog
        ref={dialogRef}
        id="mobile-nav-drawer"
        aria-label="Navigation drawer"
        className="mobile-drawer"
        onCancel={(event) => {
          event.preventDefault();
          closeDrawer();
        }}
        onClick={(event) => {
          if (
            drawerSheetRef.current &&
            !drawerSheetRef.current.contains(event.target as Node)
          ) {
            closeDrawer();
          }
        }}
      >
        <div className="flex h-dvh w-full">
          <aside
            ref={drawerSheetRef}
            className="flex h-full w-72 max-w-[82vw] flex-col border-e border-slate-800 bg-[#0b0f18] text-slate-100 shadow-2xl"
          >
            <div className="flex items-center justify-end border-b border-slate-800/80 px-4 py-3">
              <button
                type="button"
                onClick={closeDrawer}
                aria-label="Close navigation menu"
                autoFocus
                className="flex h-9 w-9 items-center justify-center rounded-lg text-slate-300 hover:bg-slate-800 hover:text-slate-100"
              >
                <CloseIcon />
              </button>
            </div>
            <div className="flex-1 sidebar-scroll">
              {renderNavContent("Mobile")}
            </div>
          </aside>
        </div>
      </dialog>

      {/* Main workspace column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex min-h-16 flex-wrap items-center justify-between gap-3 border-b border-slate-800/90 bg-[#07090f]/90 px-4 py-3 backdrop-blur-md sm:px-6 lg:px-8">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              onClick={openDrawer}
              aria-label="Open navigation menu"
              aria-expanded={drawerOpen}
              aria-controls="mobile-nav-drawer"
              className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-slate-800 bg-slate-900 text-slate-200 hover:bg-slate-800 lg:hidden"
            >
              <MenuIcon />
            </button>
            <div className="min-w-0">
              <p className="truncate text-xs font-medium uppercase tracking-wider text-slate-400">
                KartAI Commerce Bridge
              </p>
              <p className="truncate text-sm font-semibold text-slate-100">
                {activeMeta.label}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div
              aria-live="polite"
              className="flex items-center gap-2 rounded-full border border-slate-800 bg-slate-900/90 px-3 py-1.5 text-xs font-medium"
            >
              <span
                aria-hidden="true"
                className={`h-2 w-2 rounded-full ${
                  health.kind === "online"
                    ? "bg-emerald-400"
                    : health.kind === "checking"
                      ? "bg-amber-400"
                      : "bg-rose-400"
                }`}
              />
              <span className="text-slate-200">
                {health.kind === "online"
                  ? `API Online (${health.latencyMs} ms)`
                  : health.kind === "checking"
                    ? "Checking API..."
                    : "API Offline"}
              </span>
            </div>

            <button
              type="button"
              onClick={() => void checkHealth()}
              className="inline-flex min-h-9 items-center gap-2 rounded-lg border border-slate-700/80 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 transition-colors hover:bg-slate-800"
            >
              <RefreshIcon />
              <span>Recheck</span>
            </button>
          </div>
        </header>

        <main className="flex-1 px-4 py-6 sm:px-6 lg:px-8">
          <div className="mx-auto flex w-full max-w-6xl flex-col gap-6">
            <section className="flex flex-col gap-2">
              <h1
                id="dashboard-heading"
                tabIndex={-1}
                className="text-2xl font-semibold tracking-tight text-slate-50 sm:text-3xl"
              >
                {activeMeta.label}
              </h1>
              <p className="max-w-2xl text-sm leading-relaxed text-slate-400">
                {activeMeta.description}
              </p>
            </section>

            {activeSection === "overview" ? (
              <>
                {/* Summary KPI cards */}
                <section aria-label="System summary">
                  <div className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-4">
                    <article className="rounded-xl border border-slate-800 bg-[#0d111a] p-5">
                      <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
                        Backend Health
                      </p>
                      <p className="mt-2 text-2xl font-semibold text-slate-50">
                        {health.kind === "online"
                          ? "Healthy"
                          : health.kind === "checking"
                            ? "Checking..."
                            : "Unreachable"}
                      </p>
                      <p className="mt-1 truncate font-mono text-xs text-slate-400">
                        GET {API_BASE_URL}/health
                      </p>
                    </article>

                    <article className="rounded-xl border border-slate-800 bg-[#0d111a] p-5">
                      <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
                        API Version
                      </p>
                      <p className="mt-2 text-2xl font-semibold text-slate-50">
                        {health.kind === "online"
                          ? `v${health.payload.version}`
                          : "v0.1.0"}
                      </p>
                      <p className="mt-1 text-xs text-slate-400">
                        FastAPI + Uvicorn ASGI
                      </p>
                    </article>

                    <article className="rounded-xl border border-slate-800 bg-[#0d111a] p-5">
                      <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
                        Active Channels
                      </p>
                      <p className="mt-2 text-2xl font-semibold text-slate-50">
                        0 / 2
                      </p>
                      <p className="mt-1 text-xs text-slate-400">
                        WhatsApp &amp; Instagram scheduled next
                      </p>
                    </article>

                    <article className="rounded-xl border border-slate-800 bg-[#0d111a] p-5">
                      <p className="text-xs font-medium uppercase tracking-wider text-slate-400">
                        AI Assistant
                      </p>
                      <p className="mt-2 text-2xl font-semibold text-slate-50">
                        Standby
                      </p>
                      <p className="mt-1 text-xs text-slate-400">
                        Tanu &amp; AI flows deferred in Step 1
                      </p>
                    </article>
                  </div>
                </section>

                {/* Live Health Payload & Step 1 Status Table */}
                <div className="grid grid-cols-1 gap-6 xl:grid-cols-5">
                  <section className="rounded-xl border border-slate-800 bg-[#0d111a] p-5 xl:col-span-2">
                    <h2 className="text-base font-semibold text-slate-100">
                      Backend Health Response
                    </h2>
                    <p className="mt-1 text-xs text-slate-400">
                      Live payload retrieved from the FastAPI service.
                    </p>
                    <div className="mt-4 rounded-lg border border-slate-800 bg-[#07090f] p-4 font-mono text-xs leading-relaxed text-slate-300 overflow-x-auto">
                      {health.kind === "online" ? (
                        <pre>{JSON.stringify(health.payload, null, 2)}</pre>
                      ) : health.kind === "checking" ? (
                        <p className="text-slate-400">
                          Querying {API_BASE_URL}/health ...
                        </p>
                      ) : (
                        <div className="space-y-1.5 text-rose-300">
                          <p>Connection error: {health.message}</p>
                          <p className="text-slate-400">
                            Ensure Uvicorn is running on {API_BASE_URL}.
                          </p>
                        </div>
                      )}
                    </div>
                  </section>

                  <section className="rounded-xl border border-slate-800 bg-[#0d111a] p-5 xl:col-span-3">
                    <h2 className="text-base font-semibold text-slate-100">
                      Step 1 Foundation Modules
                    </h2>
                    <p className="mt-1 text-xs text-slate-400">
                      Initial platform boundaries and module rollout status.
                    </p>
                    <div className="mt-4 overflow-x-auto">
                      <table className="w-full border-collapse text-left text-sm">
                        <caption className="visually-hidden">
                          KartAI Commerce Bridge Step 1 module status
                        </caption>
                        <thead>
                          <tr className="border-b border-slate-800 text-xs uppercase tracking-wider text-slate-400">
                            <th scope="col" className="pb-3 pr-4 font-medium">
                              Module
                            </th>
                            <th scope="col" className="pb-3 pr-4 font-medium">
                              Layer
                            </th>
                            <th scope="col" className="pb-3 pr-4 font-medium">
                              Status
                            </th>
                            <th scope="col" className="pb-3 font-medium">
                              Notes
                            </th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/70">
                          {FOUNDATION_MODULES.map((row) => (
                            <tr key={row.module}>
                              <td className="py-3 pr-4 font-medium text-slate-100 whitespace-nowrap">
                                {row.module}
                              </td>
                              <td className="py-3 pr-4 text-slate-300 whitespace-nowrap">
                                {row.owner}
                              </td>
                              <td className="py-3 pr-4 whitespace-nowrap">
                                <span
                                  className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${
                                    row.status === "Active"
                                      ? "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/30"
                                      : "bg-slate-800 text-slate-300 ring-1 ring-slate-700"
                                  }`}
                                >
                                  {row.status}
                                </span>
                              </td>
                              <td className="py-3 text-xs text-slate-400">
                                {row.notes}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                </div>
              </>
            ) : (
              <section className="rounded-xl border border-slate-800 bg-[#0d111a] p-6">
                <h2 className="text-base font-semibold text-slate-100">
                  {activeMeta.label} — Step 1 Shell Placeholder
                </h2>
                <p className="mt-2 max-w-2xl text-sm leading-relaxed text-slate-400">
                  This route is wired into the responsive dashboard navigation
                  shell. Backend integrations (database, AI, WhatsApp,
                  Instagram, and Tanu) are intentionally out of scope for Step 1
                  and will connect here in subsequent milestones.
                </p>
                {activeSection === "settings" ? (
                  <dl className="mt-5 grid grid-cols-1 gap-4 border-t border-slate-800 pt-5 sm:grid-cols-2">
                    <div className="rounded-lg border border-slate-800 bg-[#07090f] p-4">
                      <dt className="text-xs font-medium uppercase tracking-wider text-slate-400">
                        API Base URL
                      </dt>
                      <dd className="mt-1 font-mono text-sm text-slate-200">
                        {API_BASE_URL}
                      </dd>
                    </div>
                    <div className="rounded-lg border border-slate-800 bg-[#07090f] p-4">
                      <dt className="text-xs font-medium uppercase tracking-wider text-slate-400">
                        Health Endpoint
                      </dt>
                      <dd className="mt-1 font-mono text-sm text-slate-200">
                        GET /health
                      </dd>
                    </div>
                  </dl>
                ) : null}
              </section>
            )}
          </div>
        </main>
      </div>
    </div>
  );
}
