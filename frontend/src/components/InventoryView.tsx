"use client";

import React, { useCallback, useEffect, useId, useMemo, useState } from "react";
import {
  ApiError,
  createInventory,
  getProduct,
  listInventory,
  listProducts,
  updateInventory,
} from "@/lib/api";
import { formatDateTime, shortUuid } from "@/lib/format";
import type { InventoryItem, Product, StockStatus } from "@/lib/types";
import { PlusIcon } from "./Icons";
import { ModalDialog } from "./ModalDialog";
import { useStoreContext } from "./StoreProvider";
import {
  EmptyState,
  ErrorAlert,
  LoadingCard,
  PageHeader,
  PaginationBar,
  StockStatusBadge,
  StoreRequiredCard,
} from "./UiPrimitives";

const PAGE_SIZE = 20;
const INTEGER_REGEX = /^-?\d+$/;

function parseStrictInt(raw: string): number | null {
  const trimmed = raw.trim();
  if (!INTEGER_REGEX.test(trimmed)) return null;
  const parsed = Number(trimmed);
  return Number.isSafeInteger(parsed) ? parsed : null;
}

export function InventoryView() {
  const { storeId, hydrated } = useStoreContext();

  const [items, setItems] = useState<InventoryItem[]>([]);
  const [trackedProductIds, setTrackedProductIds] = useState<string[]>([]);
  const [summaryTotals, setSummaryTotals] = useState({
    inStock: 0,
    lowStock: 0,
    outOfStock: 0,
    totalTracked: 0,
    isPartial: false,
  });
  const [productsById, setProductsById] = useState<Record<string, Product>>({});
  const [allProducts, setAllProducts] = useState<Product[]>([]);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(0);
  const [page, setPage] = useState(1);

  const [statusFilter, setStatusFilter] = useState<StockStatus | "all">("all");
  const [lowStockOnly, setLowStockOnly] = useState(false);

  const [resolvedKey, setResolvedKey] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [quickAdjustingId, setQuickAdjustingId] = useState<string | null>(null);

  const queryKey = storeId
    ? `${storeId}:${statusFilter}:${lowStockOnly}:${page}:${refreshTick}`
    : "";
  const loading = Boolean(hydrated && storeId && resolvedKey !== queryKey);

  // Stock adjust modal
  const [adjusting, setAdjusting] = useState<InventoryItem | null>(null);
  const [adjustMode, setAdjustMode] = useState<"delta" | "exact">("delta");
  const [deltaInput, setDeltaInput] = useState("0");
  const [exactInput, setExactInput] = useState("0");
  const [thresholdInput, setThresholdInput] = useState("5");
  const [adjustError, setAdjustError] = useState<string | null>(null);
  const [savingAdjust, setSavingAdjust] = useState(false);

  // Initialize inventory modal
  const [initOpen, setInitOpen] = useState(false);
  const [initProductId, setInitProductId] = useState("");
  const [initQty, setInitQty] = useState("10");
  const [initThreshold, setInitThreshold] = useState("5");
  const [initError, setInitError] = useState<string | null>(null);
  const [savingInit, setSavingInit] = useState(false);

  const statusSelectId = useId();
  const lowStockCheckboxId = useId();

  useEffect(() => {
    if (!hydrated || !storeId) return;
    const controller = new AbortController();
    const activeKey = `${storeId}:${statusFilter}:${lowStockOnly}:${page}:${refreshTick}`;
    const isUnfilteredFirstPage =
      statusFilter === "all" && !lowStockOnly && page === 1;

    Promise.all([
      listInventory(
        {
          storeId,
          stockStatus: statusFilter === "all" ? undefined : statusFilter,
          lowStockOnly: lowStockOnly ? true : undefined,
          page,
          pageSize: PAGE_SIZE,
        },
        controller.signal
      ),
      isUnfilteredFirstPage
        ? Promise.resolve(null)
        : listInventory({ storeId, page: 1, pageSize: 100 }, controller.signal),
      listProducts({ storeId, page: 1, pageSize: 100 }, controller.signal),
    ])
      .then(async ([invRes, unfilteredRes, prodRes]) => {
        if (controller.signal.aborted) return;

        const map: Record<string, Product> = {};
        for (const p of prodRes.items) {
          map[p.id] = p;
        }
        const missingIds = Array.from(
          new Set(
            invRes.items
              .map((inv) => inv.product_id)
              .filter((pid) => !map[pid])
          )
        );
        if (missingIds.length > 0) {
          const fetched = await Promise.all(
            missingIds.map((pid) =>
              getProduct(storeId, pid, controller.signal).catch(() => null)
            )
          );
          if (controller.signal.aborted) return;
          for (const p of fetched) {
            if (p) map[p.id] = p;
          }
        }

        const summarySource = unfilteredRes ?? invRes;
        let inStock = 0;
        let lowStock = 0;
        let outOfStock = 0;
        for (const item of summarySource.items) {
          if (item.stock_status === "in_stock") inStock += 1;
          else if (item.stock_status === "low_stock") lowStock += 1;
          else outOfStock += 1;
        }

        setError(null);
        setItems(invRes.items);
        setTotal(invRes.total);
        setTotalPages(invRes.total_pages);
        setTrackedProductIds(summarySource.items.map((i) => i.product_id));
        setSummaryTotals({
          inStock,
          lowStock,
          outOfStock,
          totalTracked: summarySource.total,
          isPartial: summarySource.total > summarySource.items.length,
        });
        setAllProducts(prodRes.items);
        setProductsById(map);
        setResolvedKey(activeKey);
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiError ? err.message : "Failed to load inventory."
        );
        setResolvedKey(activeKey);
      });

    return () => {
      controller.abort();
    };
  }, [hydrated, storeId, statusFilter, lowStockOnly, page, refreshTick]);

  const reloadInventory = useCallback(() => {
    setRefreshTick((t) => t + 1);
  }, []);

  const productsWithoutInventory = useMemo(() => {
    const tracked = new Set(trackedProductIds);
    return allProducts.filter((p) => !tracked.has(p.id));
  }, [allProducts, trackedProductIds]);

  const openAdjustModal = (item: InventoryItem) => {
    setAdjusting(item);
    setAdjustMode("delta");
    setDeltaInput("0");
    setExactInput(String(item.available_quantity));
    setThresholdInput(String(item.low_stock_threshold));
    setAdjustError(null);
  };

  const openInitModal = () => {
    setInitProductId(productsWithoutInventory[0]?.id ?? "");
    setInitQty("10");
    setInitThreshold("5");
    setInitError(null);
    setInitOpen(true);
  };

  const handleQuickStep = async (item: InventoryItem, delta: number) => {
    if (!storeId) return;
    setQuickAdjustingId(item.id);
    setError(null);
    try {
      const updated = await updateInventory(storeId, item.id, {
        quantity_delta: delta,
      });
      const productName =
        productsById[item.product_id]?.name || shortUuid(item.product_id);
      setStatusMessage(
        `Updated "${productName}" stock to ${updated.available_quantity} units.`
      );
      reloadInventory();
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Failed to adjust stock."
      );
    } finally {
      setQuickAdjustingId(null);
    }
  };

  const handleSaveAdjustment = async (
    event: React.FormEvent<HTMLFormElement>
  ) => {
    event.preventDefault();
    if (!storeId || !adjusting) return;

    const threshold = parseStrictInt(thresholdInput);
    if (threshold === null || threshold < 0) {
      setAdjustError("Low-stock threshold must be a non-negative whole number.");
      return;
    }

    const payload: {
      available_quantity?: number;
      quantity_delta?: number;
      low_stock_threshold?: number;
    } = {};

    if (adjustMode === "delta") {
      const delta = parseStrictInt(deltaInput);
      if (delta === null) {
        setAdjustError(
          "Stock adjustment must be a whole number (e.g. 10 or -2)."
        );
        return;
      }
      if (adjusting.available_quantity + delta < 0) {
        setAdjustError(
          `Adjustment cannot make stock negative (current: ${adjusting.available_quantity}).`
        );
        return;
      }
      if (delta !== 0) {
        payload.quantity_delta = delta;
      }
    } else {
      const exact = parseStrictInt(exactInput);
      if (exact === null || exact < 0) {
        setAdjustError(
          "Available quantity must be a non-negative whole number."
        );
        return;
      }
      payload.available_quantity = exact;
    }

    if (threshold !== adjusting.low_stock_threshold) {
      payload.low_stock_threshold = threshold;
    }

    if (
      payload.quantity_delta === undefined &&
      payload.available_quantity === undefined &&
      payload.low_stock_threshold === undefined
    ) {
      setAdjustError("Change quantity or low-stock threshold before saving.");
      return;
    }

    setSavingAdjust(true);
    setAdjustError(null);
    try {
      const updated = await updateInventory(storeId, adjusting.id, payload);
      const productName =
        productsById[adjusting.product_id]?.name ||
        shortUuid(adjusting.product_id);
      setStatusMessage(
        `Updated "${productName}" stock to ${updated.available_quantity} units.`
      );
      setAdjusting(null);
      reloadInventory();
    } catch (err) {
      setAdjustError(
        err instanceof ApiError ? err.message : "Failed to update inventory."
      );
    } finally {
      setSavingAdjust(false);
    }
  };

  const handleCreateInventory = async (
    event: React.FormEvent<HTMLFormElement>
  ) => {
    event.preventDefault();
    if (!storeId) return;
    if (!initProductId) {
      setInitError("Select a product.");
      return;
    }
    const qty = parseStrictInt(initQty);
    const threshold = parseStrictInt(initThreshold);
    if (qty === null || qty < 0) {
      setInitError("Initial quantity must be a whole number 0 or greater.");
      return;
    }
    if (threshold === null || threshold < 0) {
      setInitError("Low-stock threshold must be a whole number 0 or greater.");
      return;
    }

    setSavingInit(true);
    setInitError(null);
    try {
      await createInventory({
        store_id: storeId,
        product_id: initProductId,
        available_quantity: qty,
        low_stock_threshold: threshold,
      });
      setStatusMessage("Inventory record initialized.");
      setInitOpen(false);
      reloadInventory();
    } catch (err) {
      setInitError(
        err instanceof ApiError ? err.message : "Failed to initialize inventory."
      );
    } finally {
      setSavingInit(false);
    }
  };

  const previewDelta = parseStrictInt(deltaInput);
  const previewResult =
    adjusting && adjustMode === "delta" && previewDelta !== null
      ? adjusting.available_quantity + previewDelta
      : null;

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Inventory"
        description="Monitor available stock, low-stock thresholds, and apply atomic inventory adjustments."
        actions={
          storeId && productsWithoutInventory.length > 0 ? (
            <button
              type="button"
              onClick={openInitModal}
              className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white shadow-xs hover:bg-red-700"
            >
              <PlusIcon />
              Initialize Stock
            </button>
          ) : null
        }
      />

      {statusMessage ? (
        <div
          role="status"
          aria-live="polite"
          className="flex items-center justify-between gap-3 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800"
        >
          <span>{statusMessage}</span>
          <button
            type="button"
            onClick={() => setStatusMessage(null)}
            className="text-xs font-medium text-emerald-700 underline"
          >
            Dismiss
          </button>
        </div>
      ) : null}

      {!hydrated ? (
        <LoadingCard label="Restoring store session..." />
      ) : !storeId ? (
        <StoreRequiredCard sectionName="Inventory" />
      ) : (
        <>
          {/* Summary counts + Filter bar */}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                In Stock {summaryTotals.isPartial ? "(First 100)" : ""}
              </p>
              <p className="mt-1.5 text-2xl font-semibold tabular-nums text-emerald-700">
                {summaryTotals.inStock}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                Low Stock {summaryTotals.isPartial ? "(First 100)" : ""}
              </p>
              <p className="mt-1.5 text-2xl font-semibold tabular-nums text-amber-700">
                {summaryTotals.lowStock}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
              <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                Out of Stock {summaryTotals.isPartial ? "(First 100)" : ""}
              </p>
              <p className="mt-1.5 text-2xl font-semibold tabular-nums text-red-600">
                {summaryTotals.outOfStock}
              </p>
            </div>
          </div>

          <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
            <div className="flex flex-wrap items-end justify-between gap-4">
              <div className="flex flex-wrap items-end gap-4">
                <div>
                  <label
                    htmlFor={statusSelectId}
                    className="block text-xs font-medium text-slate-600"
                  >
                    Stock status
                  </label>
                  <select
                    id={statusSelectId}
                    name="stock_status"
                    value={statusFilter}
                    onChange={(e) => {
                      setPage(1);
                      setStatusFilter(e.target.value as StockStatus | "all");
                    }}
                    className="mt-1 block min-h-10 rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900 focus:border-red-600"
                  >
                    <option value="all">All statuses</option>
                    <option value="in_stock">In Stock</option>
                    <option value="low_stock">Low Stock</option>
                    <option value="out_of_stock">Out of Stock</option>
                  </select>
                </div>

                <div className="flex min-h-10 items-center gap-2 pb-1">
                  <input
                    id={lowStockCheckboxId}
                    name="low_stock_only"
                    type="checkbox"
                    checked={lowStockOnly}
                    onChange={(e) => {
                      setPage(1);
                      setLowStockOnly(e.target.checked);
                    }}
                    className="h-4 w-4 rounded border-slate-300"
                  />
                  <label
                    htmlFor={lowStockCheckboxId}
                    className="text-sm font-medium text-slate-800"
                  >
                    Low-stock &amp; out-of-stock only
                  </label>
                </div>
              </div>

              {statusFilter !== "all" || lowStockOnly ? (
                <button
                  type="button"
                  onClick={() => {
                    setStatusFilter("all");
                    setLowStockOnly(false);
                    setPage(1);
                  }}
                  className="min-h-9 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Clear filters
                </button>
              ) : null}
            </div>
          </section>

          {error ? (
            <ErrorAlert message={error} onRetry={reloadInventory} />
          ) : loading ? (
            <LoadingCard label="Loading inventory records..." />
          ) : items.length === 0 ? (
            <EmptyState
              title="No inventory records found"
              description={
                statusFilter !== "all" || lowStockOnly
                  ? "No inventory items match the selected stock status filter."
                  : productsWithoutInventory.length > 0
                    ? "Your catalog has products without inventory tracking yet. Initialize stock to manage available quantities and low-stock alerts."
                    : "Create a product first, then initialize its stock record here."
              }
              action={
                !lowStockOnly &&
                statusFilter === "all" &&
                productsWithoutInventory.length > 0 ? (
                  <button
                    type="button"
                    onClick={openInitModal}
                    className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700"
                  >
                    <PlusIcon />
                    Initialize Stock
                  </button>
                ) : undefined
              }
            />
          ) : (
            <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
              <div
                tabIndex={0}
                role="region"
                aria-labelledby="inventory-table-caption"
                className="table-wrapper"
              >
                <table className="data-table responsive-stack-table text-left text-sm">
                  <caption
                    id="inventory-table-caption"
                    className="visually-hidden"
                  >
                    Store inventory stock levels
                  </caption>
                  <thead>
                    <tr className="border-b border-slate-200 text-xs font-semibold uppercase tracking-wider text-slate-500">
                      <th scope="col" className="px-5 py-3.5">
                        Product
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        SKU
                      </th>
                      <th scope="col" className="px-4 py-3.5 text-right">
                        Available Qty
                      </th>
                      <th scope="col" className="px-4 py-3.5 text-right">
                        Low-Stock Threshold
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        Stock Status
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        Updated
                      </th>
                      <th scope="col" className="px-5 py-3.5 text-right">
                        Actions
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {items.map((item) => {
                      const product = productsById[item.product_id];
                      const displayName = product
                        ? product.name
                        : `Product ${shortUuid(item.product_id)}`;
                      const isQuickBusy = quickAdjustingId === item.id;

                      return (
                        <tr key={item.id} className="hover:bg-slate-50/70">
                          <th
                            scope="row"
                            className="px-5 py-3.5 font-medium text-slate-900"
                          >
                            <div>
                              <p className="font-semibold text-slate-900">
                                {displayName}
                              </p>
                              {product && !product.is_active ? (
                                <span className="text-[11px] font-normal text-slate-500">
                                  Inactive product
                                </span>
                              ) : null}
                            </div>
                          </th>
                          <td
                            data-label="SKU"
                            className="px-4 py-3.5 font-mono text-xs text-slate-700"
                          >
                            {product ? product.sku : shortUuid(item.product_id)}
                          </td>
                          <td
                            data-label="Available Qty"
                            className="px-4 py-3.5 text-right font-semibold tabular-nums text-slate-900"
                          >
                            {item.available_quantity}
                          </td>
                          <td
                            data-label="Low-Stock Threshold"
                            className="px-4 py-3.5 text-right tabular-nums text-slate-600"
                          >
                            {item.low_stock_threshold}
                          </td>
                          <td data-label="Stock Status" className="px-4 py-3.5">
                            <StockStatusBadge status={item.stock_status} />
                          </td>
                          <td
                            data-label="Updated"
                            className="px-4 py-3.5 text-xs text-slate-500"
                          >
                            {formatDateTime(item.updated_at)}
                          </td>
                          <td
                            data-actions="true"
                            className="px-5 py-3.5 text-right"
                          >
                            <div className="inline-flex flex-wrap items-center justify-end gap-1.5">
                              <button
                                type="button"
                                disabled={
                                  isQuickBusy || item.available_quantity <= 0
                                }
                                onClick={() => void handleQuickStep(item, -1)}
                                aria-label={`Decrease stock by 1 for ${displayName}`}
                                className="min-h-8 min-w-8 rounded-md border border-slate-300 bg-white px-2 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-45"
                              >
                                -1
                              </button>
                              <button
                                type="button"
                                disabled={isQuickBusy}
                                onClick={() => void handleQuickStep(item, 1)}
                                aria-label={`Increase stock by 1 for ${displayName}`}
                                className="min-h-8 min-w-8 rounded-md border border-slate-300 bg-white px-2 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-45"
                              >
                                +1
                              </button>
                              <button
                                type="button"
                                disabled={isQuickBusy}
                                onClick={() => openAdjustModal(item)}
                                aria-label={`Adjust stock and threshold for ${displayName}`}
                                className="min-h-8 rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                              >
                                Adjust Stock
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <PaginationBar
                page={page}
                totalPages={totalPages}
                total={total}
                pageSize={PAGE_SIZE}
                onPageChange={setPage}
              />
            </section>
          )}
        </>
      )}

      {/* Adjust Stock Dialog */}
      <ModalDialog
        open={adjusting !== null}
        onClose={() => !savingAdjust && setAdjusting(null)}
        title="Adjust Stock"
        subtitle={
          adjusting
            ? `${
                productsById[adjusting.product_id]?.name ||
                shortUuid(adjusting.product_id)
              } · Current available: ${adjusting.available_quantity}`
            : undefined
        }
      >
        {adjusting ? (
          <form onSubmit={handleSaveAdjustment} className="space-y-4" noValidate>
            {adjustError ? <ErrorAlert message={adjustError} /> : null}

            <fieldset className="space-y-2">
              <legend className="text-sm font-medium text-slate-800">
                Update Mode
              </legend>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                <label
                  htmlFor="mode-delta"
                  className={`flex cursor-pointer items-center gap-2.5 rounded-lg border px-3.5 py-2.5 text-sm ${
                    adjustMode === "delta"
                      ? "border-red-600 bg-red-50/50 text-slate-900"
                      : "border-slate-200 bg-white text-slate-700"
                  }`}
                >
                  <input
                    id="mode-delta"
                    name="adjust_mode"
                    type="radio"
                    checked={adjustMode === "delta"}
                    onChange={() => {
                      setAdjustMode("delta");
                      setAdjustError(null);
                    }}
                  />
                  <span>Relative (+/- delta)</span>
                </label>

                <label
                  htmlFor="mode-exact"
                  className={`flex cursor-pointer items-center gap-2.5 rounded-lg border px-3.5 py-2.5 text-sm ${
                    adjustMode === "exact"
                      ? "border-red-600 bg-red-50/50 text-slate-900"
                      : "border-slate-200 bg-white text-slate-700"
                  }`}
                >
                  <input
                    id="mode-exact"
                    name="adjust_mode"
                    type="radio"
                    checked={adjustMode === "exact"}
                    onChange={() => {
                      setAdjustMode("exact");
                      setAdjustError(null);
                    }}
                  />
                  <span>Set Exact Quantity</span>
                </label>
              </div>
            </fieldset>

            {adjustMode === "delta" ? (
              <div>
                <label
                  htmlFor="quantity-delta"
                  className="block text-sm font-medium text-slate-800"
                >
                  Quantity Adjustment (e.g. +10 or -2)
                </label>
                <input
                  id="quantity-delta"
                  name="quantity_delta"
                  type="number"
                  step="1"
                  autoFocus
                  value={deltaInput}
                  onChange={(e) => {
                    setDeltaInput(e.target.value);
                    if (adjustError) setAdjustError(null);
                  }}
                  className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm tabular-nums text-slate-900 focus:border-red-600"
                />
                {previewResult !== null ? (
                  <p
                    className={`mt-1.5 text-xs font-medium tabular-nums ${
                      previewResult < 0 ? "text-red-600" : "text-slate-600"
                    }`}
                  >
                    Resulting quantity: {previewResult} units
                    {previewResult < 0 ? " (invalid: cannot be negative)" : ""}
                  </p>
                ) : null}
              </div>
            ) : (
              <div>
                <label
                  htmlFor="exact-quantity"
                  className="block text-sm font-medium text-slate-800"
                >
                  New Available Quantity
                </label>
                <input
                  id="exact-quantity"
                  name="available_quantity"
                  type="number"
                  min="0"
                  step="1"
                  autoFocus
                  value={exactInput}
                  onChange={(e) => {
                    setExactInput(e.target.value);
                    if (adjustError) setAdjustError(null);
                  }}
                  className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm tabular-nums text-slate-900 focus:border-red-600"
                />
              </div>
            )}

            <div>
              <label
                htmlFor="low-stock-threshold"
                className="block text-sm font-medium text-slate-800"
              >
                Low-Stock Alert Threshold
              </label>
              <input
                id="low-stock-threshold"
                name="low_stock_threshold"
                type="number"
                min="0"
                step="1"
                value={thresholdInput}
                onChange={(e) => {
                  setThresholdInput(e.target.value);
                  if (adjustError) setAdjustError(null);
                }}
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm tabular-nums text-slate-900 focus:border-red-600"
              />
            </div>

            <div className="flex justify-end gap-2.5 border-t border-slate-200 pt-4">
              <button
                type="button"
                disabled={savingAdjust}
                onClick={() => setAdjusting(null)}
                className="min-h-10 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={savingAdjust}
                className="min-h-10 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-60"
              >
                {savingAdjust ? "Updating..." : "Apply Stock Update"}
              </button>
            </div>
          </form>
        ) : null}
      </ModalDialog>

      {/* Initialize Inventory Dialog */}
      <ModalDialog
        open={initOpen}
        onClose={() => !savingInit && setInitOpen(false)}
        title="Initialize Product Inventory"
        subtitle="Create an inventory tracking record for an untracked store product."
      >
        <form onSubmit={handleCreateInventory} className="space-y-4" noValidate>
          {initError ? <ErrorAlert message={initError} /> : null}

          <div>
            <label
              htmlFor="init-product"
              className="block text-sm font-medium text-slate-800"
            >
              Product
            </label>
            <select
              id="init-product"
              name="product_id"
              autoFocus
              value={initProductId}
              onChange={(e) => {
                setInitProductId(e.target.value);
                if (initError) setInitError(null);
              }}
              className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 focus:border-red-600"
            >
              {productsWithoutInventory.map((product) => (
                <option key={product.id} value={product.id}>
                  {product.name} ({product.sku})
                </option>
              ))}
            </select>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="init-qty"
                className="block text-sm font-medium text-slate-800"
              >
                Initial Available Quantity
              </label>
              <input
                id="init-qty"
                name="available_quantity"
                type="number"
                min="0"
                step="1"
                value={initQty}
                onChange={(e) => {
                  setInitQty(e.target.value);
                  if (initError) setInitError(null);
                }}
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm tabular-nums text-slate-900 focus:border-red-600"
              />
            </div>

            <div>
              <label
                htmlFor="init-threshold"
                className="block text-sm font-medium text-slate-800"
              >
                Low-Stock Threshold
              </label>
              <input
                id="init-threshold"
                name="low_stock_threshold"
                type="number"
                min="0"
                step="1"
                value={initThreshold}
                onChange={(e) => {
                  setInitThreshold(e.target.value);
                  if (initError) setInitError(null);
                }}
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm tabular-nums text-slate-900 focus:border-red-600"
              />
            </div>
          </div>

          <div className="flex justify-end gap-2.5 border-t border-slate-200 pt-4">
            <button
              type="button"
              disabled={savingInit}
              onClick={() => setInitOpen(false)}
              className="min-h-10 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={savingInit}
              className="min-h-10 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-60"
            >
              {savingInit ? "Creating..." : "Create Inventory Record"}
            </button>
          </div>
        </form>
      </ModalDialog>
    </div>
  );
}
