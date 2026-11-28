"use client";

import React, { useId, useState } from "react";
import { API_URL } from "@/lib/api";
import { formatDateTime, isValidUuid } from "@/lib/format";
import { useStoreContext } from "./StoreProvider";
import { PageHeader } from "./UiPrimitives";

const CAPABILITIES = [
  {
    feature: "Products CRUD & Soft Deactivation",
    endpoint: "/api/v1/products",
    status: "Connected",
  },
  {
    feature: "Inventory & Atomic Adjustments",
    endpoint: "/api/v1/inventory",
    status: "Connected",
  },
  {
    feature: "Orders, Line Items & Transitions",
    endpoint: "/api/v1/orders",
    status: "Connected",
  },
  {
    feature: "Customers & Channel Identifiers",
    endpoint: "/api/v1/customers",
    status: "Connected",
  },
  {
    feature: "Service & PostgreSQL Health",
    endpoint: "/health, /health/db",
    status: "Connected",
  },
  {
    feature: "Store Discovery / Seller Auth",
    endpoint: "/api/v1/stores (pending)",
    status: "Awaiting Backend",
  },
  {
    feature: "Assistant HTTP Chat Route",
    endpoint: "/api/v1/assistant (pending)",
    status: "Awaiting Backend",
  },
  {
    feature: "WhatsApp / Instagram Connectors",
    endpoint: "/api/v1/channels (pending)",
    status: "Awaiting Backend",
  },
];

export function SettingsView() {
  const {
    storeId,
    demoStore,
    isDemoStoreActive,
    setStoreId,
    connectDemoStore,
    clearStoreId,
    health,
    recheckHealth,
  } = useStoreContext();

  const [draftOverride, setDraftOverride] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);

  const storeInputId = useId();
  const draftStoreId = draftOverride ?? storeId;

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const cleaned = draftStoreId.trim();
    if (!cleaned) {
      setFormError("Store UUID is required.");
      return;
    }
    if (!isValidUuid(cleaned)) {
      setFormError("Enter a valid UUID (8-4-4-4-12 hex format).");
      return;
    }
    setStoreId(cleaned);
    setDraftOverride(null);
    setFormError(null);
    setSavedNotice("Store UUID saved for all dashboard queries.");
  };

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Settings"
        description="Configure your active Store UUID scope, inspect FastAPI health, and view Stage 1 backend integration coverage."
      />

      {savedNotice ? (
        <div
          role="status"
          aria-live="polite"
          className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
        >
          {savedNotice}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        {/* Store Context Configuration */}
        <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs lg:col-span-6">
          <h2 className="text-base font-semibold text-slate-900">
            Store Scope Context
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            All v1 endpoints require{" "}
            <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-800">
              store_id
            </code>
            . Use the configured local demo store or supply a custom Store UUID.
          </p>

          {demoStore ? (
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3.5">
              <div>
                <p className="text-sm font-semibold text-slate-900">
                  {demoStore.name}
                </p>
                <p className="text-xs text-slate-600">
                  {demoStore.default_currency} · {demoStore.timezone}
                </p>
              </div>
              {isDemoStoreActive ? (
                <span className="rounded-full bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-700 ring-1 ring-inset ring-emerald-600/20">
                  Demo Connected
                </span>
              ) : (
                <button
                  type="button"
                  onClick={() => {
                    connectDemoStore();
                    setDraftOverride(null);
                    setFormError(null);
                    setSavedNotice(`Connected to ${demoStore.name}.`);
                  }}
                  className="min-h-9 rounded-lg bg-red-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-red-700"
                >
                  Connect Demo Store
                </button>
              )}
            </div>
          ) : null}

          <form onSubmit={handleSubmit} className="mt-4 space-y-4" noValidate>
            <div>
              <label
                htmlFor={storeInputId}
                className="block text-sm font-medium text-slate-800"
              >
                Active Store UUID
              </label>
              <input
                id={storeInputId}
                name="store_id"
                type="text"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={draftStoreId}
                onChange={(e) => {
                  setDraftOverride(e.target.value);
                  if (formError) setFormError(null);
                  if (savedNotice) setSavedNotice(null);
                }}
                placeholder="00000000-0000-0000-0000-000000000000"
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 font-mono text-sm text-slate-900 focus:border-red-600"
              />
              {formError ? (
                <p role="alert" className="mt-1.5 text-xs font-medium text-red-600">
                  {formError}
                </p>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              <button
                type="submit"
                className="min-h-10 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700"
              >
                Save Store ID
              </button>
              {storeId ? (
                <button
                  type="button"
                  onClick={() => {
                    clearStoreId();
                    setDraftOverride("");
                    setSavedNotice("Disconnected Store UUID.");
                  }}
                  className="min-h-10 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
                >
                  Clear
                </button>
              ) : null}
            </div>
          </form>
        </section>

        {/* Backend Health Diagnostics */}
        <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs lg:col-span-6">
          <div className="flex items-center justify-between gap-3">
            <h2 className="text-base font-semibold text-slate-900">
              Backend Diagnostics
            </h2>
            <button
              type="button"
              onClick={() => void recheckHealth()}
              className="min-h-9 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Run Check
            </button>
          </div>

          <dl className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
              <dt className="text-xs font-medium text-slate-500">
                NEXT_PUBLIC_API_URL
              </dt>
              <dd className="mt-1 break-all font-mono text-xs text-slate-900">
                {API_URL}
              </dd>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
              <dt className="text-xs font-medium text-slate-500">
                FastAPI Status
              </dt>
              <dd className="mt-1 text-sm font-semibold text-slate-900">
                {health.kind === "online"
                  ? `Online (${health.latencyMs} ms · v${health.payload.version})`
                  : health.kind === "checking"
                    ? "Checking..."
                    : `Offline (${health.message})`}
              </dd>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
              <dt className="text-xs font-medium text-slate-500">
                PostgreSQL Health
              </dt>
              <dd className="mt-1 text-sm font-semibold text-slate-900">
                {health.kind === "online"
                  ? health.db
                    ? "Connected (SELECT 1)"
                    : health.dbError || "Error"
                  : "—"}
              </dd>
            </div>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
              <dt className="text-xs font-medium text-slate-500">
                Last Checked
              </dt>
              <dd className="mt-1 text-xs text-slate-700">
                {health.kind === "online"
                  ? formatDateTime(health.payload.timestamp)
                  : "—"}
              </dd>
            </div>
          </dl>
        </section>
      </div>

      {/* API Integration Matrix */}
      <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
        <div className="border-b border-slate-200 px-6 py-4">
          <h2 className="text-base font-semibold text-slate-900">
            Backend Integration Coverage
          </h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Live FastAPI endpoints vs modules awaiting backend support in
            upcoming stages.
          </p>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-sm">
            <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
              <tr>
                <th scope="col" className="px-6 py-3">
                  Capability
                </th>
                <th scope="col" className="px-4 py-3">
                  Endpoint
                </th>
                <th scope="col" className="px-6 py-3">
                  Stage 1 Status
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {CAPABILITIES.map((row) => (
                <tr key={row.feature}>
                  <td className="px-6 py-3 font-medium text-slate-900">
                    {row.feature}
                  </td>
                  <td className="px-4 py-3 font-mono text-xs text-slate-600">
                    {row.endpoint}
                  </td>
                  <td className="px-6 py-3">
                    <span
                      className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${
                        row.status === "Connected"
                          ? "bg-emerald-50 text-emerald-700 ring-emerald-600/20"
                          : "bg-slate-100 text-slate-700 ring-slate-500/20"
                      }`}
                    >
                      {row.status}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
