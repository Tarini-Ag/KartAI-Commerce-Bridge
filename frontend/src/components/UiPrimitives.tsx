"use client";

import React from "react";
import { getOrderStatusLabel, getStockStatusLabel } from "@/lib/format";
import type { OrderStatus, StockStatus } from "@/lib/types";
import { AlertTriangleIcon, StoreIcon } from "./Icons";
import { useStoreContext } from "./StoreProvider";

export function PageHeader({
  title,
  description,
  actions,
}: {
  title: string;
  description: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
      <div className="min-w-0">
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900 sm:text-[1.75rem]">
          {title}
        </h1>
        <p className="mt-1 max-w-2xl text-sm text-slate-600">{description}</p>
      </div>
      {actions ? (
        <div className="flex shrink-0 flex-wrap items-center gap-2.5">
          {actions}
        </div>
      ) : null}
    </div>
  );
}

export function StockStatusBadge({ status }: { status: StockStatus }) {
  const styles: Record<StockStatus, string> = {
    in_stock: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
    low_stock: "bg-amber-50 text-amber-800 ring-amber-600/25",
    out_of_stock: "bg-red-50 text-red-700 ring-red-600/20",
  };
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${styles[status]}`}
    >
      <span
        aria-hidden="true"
        className={`h-1.5 w-1.5 rounded-full ${
          status === "in_stock"
            ? "bg-emerald-500"
            : status === "low_stock"
              ? "bg-amber-500"
              : "bg-red-600"
        }`}
      />
      {getStockStatusLabel(status)}
    </span>
  );
}

export function OrderStatusBadge({ status }: { status: OrderStatus }) {
  const styles: Record<OrderStatus, string> = {
    pending: "bg-amber-50 text-amber-800 ring-amber-600/25",
    confirmed: "bg-sky-50 text-sky-700 ring-sky-600/20",
    paid: "bg-indigo-50 text-indigo-700 ring-indigo-600/20",
    fulfilled: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
    cancelled: "bg-red-50 text-red-700 ring-red-600/20",
    refunded: "bg-slate-100 text-slate-700 ring-slate-500/20",
  };
  return (
    <span
      className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${styles[status]}`}
    >
      {getOrderStatusLabel(status)}
    </span>
  );
}

export function StoreRequiredCard({ sectionName }: { sectionName: string }) {
  const { demoStore, demoChecking, connectDemoStore, openStoreModal, health, recheckHealth } =
    useStoreContext();

  if (demoChecking) {
    return <LoadingCard label="Checking local demo store configuration..." />;
  }

  return (
    <section className="space-y-4">
      {!demoStore && health.kind === "offline" ? (
        <ErrorAlert
          message={health.message}
          onRetry={() => {
            void recheckHealth();
          }}
        />
      ) : null}

      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center shadow-xs">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-red-50 text-red-600">
          <StoreIcon className="h-6 w-6" />
        </div>
        <h2 className="mt-4 text-base font-semibold text-slate-900">
          {demoStore
            ? `Connect ${demoStore.name} to View ${sectionName}`
            : `Connect a Store to View ${sectionName}`}
        </h2>
        <p className="mx-auto mt-2 max-w-lg text-sm leading-relaxed text-slate-600">
          {demoStore
            ? `Your local demo store (${demoStore.name}) is ready. Connect in one click without copying a UUID, or switch to a custom store.`
            : `KartAI enforces strict store-level tenant isolation on all backend APIs. Connect the local demo store or enter an existing store UUID to load live ${sectionName.toLowerCase()} data from PostgreSQL.`}
        </p>
        <div className="mt-5 flex flex-wrap justify-center gap-2.5">
          {demoStore ? (
            <button
              type="button"
              onClick={connectDemoStore}
              className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-red-700"
            >
              <StoreIcon className="h-4 w-4" />
              Connect {demoStore.name}
            </button>
          ) : null}
          <button
            type="button"
            onClick={openStoreModal}
            className={`inline-flex min-h-10 items-center gap-2 rounded-lg px-4 py-2 text-sm font-medium transition-colors ${
              demoStore
                ? "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                : "bg-red-600 text-white hover:bg-red-700"
            }`}
          >
            {demoStore ? "Enter Custom Store UUID" : "Connect Store UUID"}
          </button>
        </div>
      </div>
    </section>
  );
}

export function ErrorAlert({
  message,
  onRetry,
}: {
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="flex flex-col gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3.5 text-sm text-red-800 sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="flex items-start gap-2.5">
        <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
        <span>{message}</span>
      </div>
      {onRetry ? (
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex min-h-8 shrink-0 items-center justify-center rounded-md border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-700 hover:bg-red-100"
        >
          Retry
        </button>
      ) : null}
    </div>
  );
}

export function LoadingCard({ label = "Loading records..." }: { label?: string }) {
  return (
    <div
      role="progressbar"
      aria-label={label}
      className="rounded-xl border border-slate-200 bg-white p-8 shadow-xs"
    >
      <div className="space-y-3 animate-pulse">
        <div className="h-4 w-48 rounded bg-slate-200" />
        <div className="h-10 w-full rounded bg-slate-100" />
        <div className="h-10 w-full rounded bg-slate-100" />
        <div className="h-10 w-3/4 rounded bg-slate-100" />
      </div>
      <p className="mt-4 text-xs text-slate-500">{label}</p>
    </div>
  );
}

export function EmptyState({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="rounded-xl border border-dashed border-slate-300 bg-white px-6 py-12 text-center">
      <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
      <p className="mx-auto mt-1.5 max-w-md text-sm text-slate-600">
        {description}
      </p>
      {action ? <div className="mt-5 flex justify-center">{action}</div> : null}
    </div>
  );
}

export function PaginationBar({
  page,
  totalPages,
  total,
  pageSize,
  onPageChange,
}: {
  page: number;
  totalPages: number;
  total: number;
  pageSize: number;
  onPageChange: (nextPage: number) => void;
}) {
  if (total === 0) return null;
  const start = (page - 1) * pageSize + 1;
  const end = Math.min(page * pageSize, total);

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-5 py-3.5 text-xs text-slate-600">
      <p className="tabular-nums">
        Showing <span className="font-semibold text-slate-900">{start}</span>–
        <span className="font-semibold text-slate-900">{end}</span> of{" "}
        <span className="font-semibold text-slate-900">{total}</span>
      </p>
      <div className="flex items-center gap-2">
        <button
          type="button"
          disabled={page <= 1}
          onClick={() => onPageChange(page - 1)}
          className="min-h-8 rounded-md border border-slate-300 bg-white px-3 py-1 font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-45"
        >
          Previous
        </button>
        <span className="tabular-nums font-medium text-slate-700">
          Page {page} of {Math.max(1, totalPages)}
        </span>
        <button
          type="button"
          disabled={page >= totalPages}
          onClick={() => onPageChange(page + 1)}
          className="min-h-8 rounded-md border border-slate-300 bg-white px-3 py-1 font-medium text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-45"
        >
          Next
        </button>
      </div>
    </div>
  );
}
