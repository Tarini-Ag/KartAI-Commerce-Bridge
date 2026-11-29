"use client";

import React, { useCallback, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { shortUuid } from "@/lib/format";
import {
  AssistantIcon,
  ChannelsIcon,
  CloseIcon,
  CustomersIcon,
  InstagramIcon,
  InventoryIcon,
  LayoutDashboardIcon,
  MenuIcon,
  OrdersIcon,
  ProductsIcon,
  RefreshIcon,
  SettingsIcon,
  StoreIcon,
} from "./Icons";
import { useStoreContext } from "./StoreProvider";

interface NavItem {
  href: string;
  label: string;
  subtitle: string;
  badge?: string;
  icon: React.ComponentType<{ className?: string }>;
}

const NAV_ITEMS: NavItem[] = [
  {
    href: "/",
    label: "Overview",
    subtitle: "Store performance, orders, and inventory alerts.",
    icon: LayoutDashboardIcon,
  },
  {
    href: "/products",
    label: "Products",
    subtitle: "Manage store catalog, SKUs, pricing, and availability.",
    icon: ProductsIcon,
  },
  {
    href: "/inventory",
    label: "Inventory",
    subtitle: "Track stock levels, thresholds, and restock adjustments.",
    icon: InventoryIcon,
  },
  {
    href: "/orders",
    label: "Orders",
    subtitle: "Inspect orders, line items, and fulfillment status transitions.",
    icon: OrdersIcon,
  },
  {
    href: "/customers",
    label: "Customers",
    subtitle: "Customer directory with phone, email, and channel IDs.",
    icon: CustomersIcon,
  },
  {
    href: "/assistant",
    label: "AI Assistant",
    subtitle: "Seller & buyer assistant orchestration readiness.",
    badge: "Stage 2",
    icon: AssistantIcon,
  },
  {
    href: "/channels",
    label: "Channels",
    subtitle: "WhatsApp commerce simulator connected to live store data.",
    badge: "Stage 2",
    icon: ChannelsIcon,
  },
  {
    href: "/instagram",
    label: "Instagram DM",
    subtitle: "Instagram Direct Messages buyer shopping simulator.",
    badge: "Demo",
    icon: InstagramIcon,
  },
  {
    href: "/settings",
    label: "Settings",
    subtitle: "Store context, backend API URL, and diagnostics.",
    icon: SettingsIcon,
  },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const {
    storeId,
    hydrated,
    demoStore,
    demoChecking,
    isDemoStoreActive,
    connectDemoStore,
    openStoreModal,
    health,
    recheckHealth,
  } = useStoreContext();

  const [drawerOpen, setDrawerOpen] = useState(false);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const drawerSheetRef = useRef<HTMLElement>(null);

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

  const activeItem =
    NAV_ITEMS.find((item) =>
      item.href === "/" ? pathname === "/" : pathname.startsWith(item.href)
    ) ?? NAV_ITEMS[0];

  const renderNav = (navLabel: string) => (
    <div className="flex h-full flex-col justify-between gap-6 p-4">
      <div className="flex min-w-0 flex-col gap-6">
        <Link
          href="/"
          onClick={closeDrawer}
          className="flex items-center gap-3 rounded-lg px-2 py-1.5 transition-colors hover:bg-white/5"
        >
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-red-600 text-xs font-bold tracking-tight text-white shadow-sm">
            KA
          </div>
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold tracking-tight text-white">
              KartAI Bridge
            </p>
            <p className="truncate text-xs text-zinc-400">
              Seller Operations
            </p>
          </div>
        </Link>

        <nav aria-label={navLabel}>
          <ul className="flex flex-col gap-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const isActive =
                item.href === "/"
                  ? pathname === "/"
                  : pathname.startsWith(item.href);

              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    onClick={closeDrawer}
                    aria-current={isActive ? "page" : undefined}
                    className={`group relative flex min-h-10 w-full items-center justify-between gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                      isActive
                        ? "bg-[#22252d] text-white"
                        : "text-zinc-400 hover:bg-white/5 hover:text-zinc-100"
                    }`}
                  >
                    {isActive ? (
                      <span
                        aria-hidden="true"
                        className="absolute inset-y-2 left-0 w-0.5 rounded-r bg-red-500"
                      />
                    ) : null}
                    <span className="flex min-w-0 items-center gap-3">
                      <Icon
                        className={`h-4 w-4 shrink-0 ${
                          isActive
                            ? "text-red-500"
                            : "text-zinc-400 group-hover:text-zinc-200"
                        }`}
                      />
                      <span className="truncate">{item.label}</span>
                    </span>
                    {item.badge ? (
                      <span className="shrink-0 rounded-md bg-zinc-800 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-zinc-400">
                        {item.badge}
                      </span>
                    ) : null}
                  </Link>
                </li>
              );
            })}
          </ul>
        </nav>
      </div>

      <div className="rounded-xl border border-[#282c34] bg-[#1c1f26] p-3.5">
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
            Store Scope
          </span>
          <span
            className={`h-2 w-2 rounded-full ${
              storeId ? "bg-emerald-400" : "bg-amber-400"
            }`}
          />
        </div>
        <p className="mt-1.5 truncate text-xs font-medium text-zinc-200">
          {!hydrated || (!storeId && demoChecking)
            ? "Connecting..."
            : isDemoStoreActive && demoStore
              ? demoStore.name
              : storeId
                ? shortUuid(storeId)
                : "Not connected"}
        </p>
        {isDemoStoreActive ? (
          <p className="mt-0.5 truncate font-mono text-[10px] text-zinc-400">
            Demo · {shortUuid(storeId)}
          </p>
        ) : null}
        <button
          type="button"
          onClick={() => {
            closeDrawer();
            if (!storeId && demoStore) {
              connectDemoStore();
            } else {
              openStoreModal();
            }
          }}
          className="mt-3 inline-flex min-h-8 w-full items-center justify-center rounded-md border border-zinc-700 bg-zinc-800/80 px-2.5 py-1.5 text-xs font-medium text-zinc-200 transition-colors hover:bg-zinc-700"
        >
          {storeId
            ? "Switch Store"
            : demoStore
              ? "Connect Demo Store"
              : "Connect Store"}
        </button>
      </div>
    </div>
  );

  return (
    <div className="min-h-dvh w-full lg:grid lg:grid-cols-[252px_minmax(0,1fr)]">
      <a href="#main-content" className="skip-link visually-hidden">
        Skip to main content
      </a>

      {/* Desktop dark charcoal sidebar */}
      <aside className="hidden border-e border-[#282c34] bg-[#16181d] lg:block">
        <div className="sticky top-0 h-dvh sidebar-scroll">
          {renderNav("Primary")}
        </div>
      </aside>

      {/* Mobile native modal navigation drawer */}
      <dialog
        ref={dialogRef}
        id="mobile-nav-drawer"
        aria-label="Navigation menu"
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
            className="flex h-full w-72 max-w-[82vw] flex-col border-e border-[#282c34] bg-[#16181d] text-white shadow-2xl"
          >
            <div className="flex items-center justify-between border-b border-[#282c34] px-4 py-3">
              <span className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
                Navigation
              </span>
              <button
                type="button"
                onClick={closeDrawer}
                aria-label="Close navigation menu"
                autoFocus
                className="flex h-9 w-9 items-center justify-center rounded-lg text-zinc-300 hover:bg-white/10 hover:text-white"
              >
                <CloseIcon />
              </button>
            </div>
            <div className="flex-1 sidebar-scroll">{renderNav("Mobile")}</div>
          </aside>
        </div>
      </dialog>

      {/* Light main workspace */}
      <div className="flex min-w-0 flex-1 flex-col bg-[#f6f7f9]">
        <header className="sticky top-0 z-20 flex min-h-16 flex-wrap items-center justify-between gap-3 border-b border-slate-200 bg-white/95 px-4 py-2.5 backdrop-blur sm:px-6 lg:px-8">
          <div className="flex min-w-0 items-center gap-3">
            <button
              type="button"
              onClick={openDrawer}
              aria-label="Open navigation menu"
              aria-expanded={drawerOpen}
              aria-controls="mobile-nav-drawer"
              className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 lg:hidden"
            >
              <MenuIcon />
            </button>
            <div className="min-w-0">
              <p className="truncate text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                KartAI Commerce Bridge
              </p>
              <p className="truncate text-sm font-semibold text-slate-900">
                {activeItem.label}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => {
                if (!storeId && demoStore) {
                  connectDemoStore();
                } else {
                  openStoreModal();
                }
              }}
              className="inline-flex min-h-9 items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:border-slate-300 hover:bg-slate-100"
            >
              <StoreIcon className="h-3.5 w-3.5 text-slate-500" />
              <span>
                {!hydrated || (!storeId && demoChecking)
                  ? "Store: Connecting..."
                  : isDemoStoreActive && demoStore
                    ? demoStore.name
                    : storeId
                      ? `Store: ${shortUuid(storeId)}`
                      : demoStore
                        ? `Connect ${demoStore.name}`
                        : "Connect Store"}
              </span>
            </button>

            <div
              aria-live="polite"
              className="inline-flex min-h-9 items-center gap-2 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700"
            >
              <span
                aria-hidden="true"
                className={`h-2 w-2 rounded-full ${
                  health.kind === "online"
                    ? "bg-emerald-500"
                    : health.kind === "checking"
                      ? "bg-amber-500"
                      : "bg-red-600"
                }`}
              />
              <span>
                {health.kind === "online"
                  ? `API Online (${health.latencyMs} ms)`
                  : health.kind === "checking"
                    ? "Checking API..."
                    : "API Offline"}
              </span>
            </div>

            <button
              type="button"
              onClick={() => void recheckHealth()}
              aria-label="Recheck backend health"
              className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50"
            >
              <RefreshIcon className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Recheck</span>
            </button>
          </div>
        </header>

        <main id="main-content" tabIndex={-1} className="flex-1 px-4 py-6 sm:px-6 lg:px-8">
          <div className="mx-auto flex w-full max-w-7xl flex-col gap-6">
            {children}
          </div>
        </main>
      </div>
    </div>
  );
}
