"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  ApiError,
  API_URL,
  listCustomers,
  listInventory,
  listOrders,
  listProducts,
} from "@/lib/api";
import {
  formatDateTime,
  formatMoney,
  formatShortDate,
  isUtcSameDay,
  shortUuid,
  toNumericAmount,
} from "@/lib/format";
import {
  REALIZED_REVENUE_STATUSES,
  type Customer,
  type InventoryItem,
  type Order,
  type Product,
} from "@/lib/types";
import { useStoreContext } from "./StoreProvider";
import {
  EmptyState,
  ErrorAlert,
  LoadingCard,
  OrderStatusBadge,
  PageHeader,
  StockStatusBadge,
  StoreRequiredCard,
} from "./UiPrimitives";

interface OverviewData {
  ordersTotal: number;
  orders: Order[];
  productsTotal: number;
  products: Product[];
  lowStockTotal: number;
  lowStockItems: InventoryItem[];
  customersById: Record<string, Customer>;
}

export function OverviewView() {
  const { storeId, hydrated, health, recheckHealth } = useStoreContext();
  const [data, setData] = useState<OverviewData | null>(null);
  const [resolvedKey, setResolvedKey] = useState<string>("");
  const [refreshTick, setRefreshTick] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const queryKey = storeId ? `${storeId}:${refreshTick}` : "";
  const loading = Boolean(hydrated && storeId && resolvedKey !== queryKey);

  useEffect(() => {
    if (!hydrated || !storeId) return;
    const controller = new AbortController();
    const activeKey = `${storeId}:${refreshTick}`;

    Promise.all([
      listOrders({ storeId, page: 1, pageSize: 100 }, controller.signal),
      listProducts({ storeId, page: 1, pageSize: 100 }, controller.signal),
      listInventory(
        { storeId, lowStockOnly: true, page: 1, pageSize: 100 },
        controller.signal
      ),
      listCustomers({ storeId, page: 1, pageSize: 100 }, controller.signal),
    ])
      .then(([ordersRes, productsRes, lowStockRes, customersRes]) => {
        if (controller.signal.aborted) return;
        const customersById: Record<string, Customer> = {};
        for (const customer of customersRes.items) {
          customersById[customer.id] = customer;
        }
        setError(null);
        setData({
          ordersTotal: ordersRes.total,
          orders: ordersRes.items,
          productsTotal: productsRes.total,
          products: productsRes.items,
          lowStockTotal: lowStockRes.total,
          lowStockItems: lowStockRes.items,
          customersById,
        });
        setResolvedKey(activeKey);
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        const msg =
          err instanceof ApiError
            ? err.message
            : "Failed to load store overview metrics.";
        setError(msg);
        setResolvedKey(activeKey);
      });

    return () => {
      controller.abort();
    };
  }, [hydrated, storeId, refreshTick]);

  const reloadOverview = useCallback(() => {
    setRefreshTick((t) => t + 1);
  }, []);

  const metrics = useMemo(() => {
    if (!data) return null;

    const now = new Date();
    const todaysOrders = data.orders.filter((order) =>
      isUtcSameDay(order.placed_at, now)
    );

    const revenueByCurrency = new Map<string, number>();
    const pendingByCurrency = new Map<string, number>();
    let realizedCount = 0;

    for (const order of data.orders) {
      const amt = toNumericAmount(order.total_amount);
      if (REALIZED_REVENUE_STATUSES.has(order.status)) {
        realizedCount += 1;
        revenueByCurrency.set(
          order.currency,
          (revenueByCurrency.get(order.currency) ?? 0) + amt
        );
      } else if (order.status === "pending") {
        pendingByCurrency.set(
          order.currency,
          (pendingByCurrency.get(order.currency) ?? 0) + amt
        );
      }
    }

    const activeProducts = data.products.filter((p) => p.is_active).length;
    const outOfStockCount = data.lowStockItems.filter(
      (i) => i.stock_status === "out_of_stock"
    ).length;

    // Group daily realized sales & order counts strictly from real orders.
    const dailyMap = new Map<
      string,
      {
        dateKey: string;
        label: string;
        orderCount: number;
        realizedRevenue: number;
        currency: string;
      }
    >();
    const sortedOrders = [...data.orders].sort(
      (a, b) =>
        new Date(a.placed_at).getTime() - new Date(b.placed_at).getTime()
    );
    for (const order of sortedOrders) {
      const parsed = new Date(order.placed_at);
      if (Number.isNaN(parsed.getTime())) continue;
      const key = `${parsed.getFullYear()}-${String(parsed.getMonth() + 1).padStart(2, "0")}-${String(parsed.getDate()).padStart(2, "0")}`;
      const existing = dailyMap.get(key) ?? {
        dateKey: key,
        label: formatShortDate(order.placed_at),
        orderCount: 0,
        realizedRevenue: 0,
        currency: order.currency,
      };
      existing.orderCount += 1;
      if (REALIZED_REVENUE_STATUSES.has(order.status)) {
        existing.realizedRevenue += toNumericAmount(order.total_amount);
      }
      dailyMap.set(key, existing);
    }
    const dailySeries = Array.from(dailyMap.values()).slice(-10);

    // Compute top-selling products strictly from real non-cancelled/non-refunded order items.
    const productSalesMap = new Map<
      string,
      {
        key: string;
        productName: string;
        sku: string;
        unitsSold: number;
        revenue: number;
        currency: string;
      }
    >();
    for (const order of data.orders) {
      if (!REALIZED_REVENUE_STATUSES.has(order.status)) continue;
      for (const item of order.items) {
        const key = `${item.sku}:${order.currency}`;
        const prev = productSalesMap.get(key) ?? {
          key,
          productName: item.product_name,
          sku: item.sku,
          unitsSold: 0,
          revenue: 0,
          currency: order.currency,
        };
        prev.unitsSold += item.quantity;
        prev.revenue += toNumericAmount(item.line_total);
        productSalesMap.set(key, prev);
      }
    }
    const topProducts = Array.from(productSalesMap.values())
      .sort((a, b) => b.unitsSold - a.unitsSold || b.revenue - a.revenue)
      .slice(0, 5);

    const productsById: Record<string, Product> = {};
    for (const product of data.products) {
      productsById[product.id] = product;
    }

    return {
      todaysOrdersCount: todaysOrders.length,
      revenueEntries: Array.from(revenueByCurrency.entries()),
      pendingEntries: Array.from(pendingByCurrency.entries()),
      realizedCount,
      activeProducts,
      outOfStockCount,
      dailySeries,
      topProducts,
      productsById,
    };
  }, [data]);

  const maxDailyRevenue = useMemo(() => {
    if (!metrics || metrics.dailySeries.length === 0) return 0;
    return Math.max(...metrics.dailySeries.map((d) => d.realizedRevenue), 0);
  }, [metrics]);

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Store Overview"
        description="Real-time operational snapshot across catalog, inventory, and store orders."
        actions={
          storeId ? (
            <button
              type="button"
              onClick={() => {
                void recheckHealth();
                reloadOverview();
              }}
              className="inline-flex min-h-9 items-center rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Refresh Data
            </button>
          ) : null
        }
      />

      {!hydrated ? (
        <LoadingCard label="Restoring store session..." />
      ) : !storeId ? (
        <>
          <StoreRequiredCard sectionName="Overview" />
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <h2 className="text-sm font-semibold text-slate-900">
              Backend Connectivity
            </h2>
            <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-3">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <p className="text-xs font-medium text-slate-500">API Service</p>
                <p className="mt-1 text-sm font-semibold text-slate-900">
                  {health.kind === "online"
                    ? `Online (${health.latencyMs} ms)`
                    : health.kind === "checking"
                      ? "Checking..."
                      : "Offline"}
                </p>
                <p className="mt-0.5 truncate font-mono text-[11px] text-slate-500">
                  {API_URL}/health
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <p className="text-xs font-medium text-slate-500">PostgreSQL</p>
                <p className="mt-1 text-sm font-semibold text-slate-900">
                  {health.kind === "online"
                    ? health.db
                      ? "Connected"
                      : health.dbError || "Unavailable"
                    : "Waiting on API"}
                </p>
                <p className="mt-0.5 font-mono text-[11px] text-slate-500">
                  GET /health/db
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <p className="text-xs font-medium text-slate-500">API Version</p>
                <p className="mt-1 text-sm font-semibold text-slate-900">
                  {health.kind === "online"
                    ? `v${health.payload.version}`
                    : "—"}
                </p>
                <p className="mt-0.5 text-[11px] text-slate-500">
                  FastAPI v1 endpoints ready
                </p>
              </div>
            </div>
          </section>
        </>
      ) : error ? (
        <ErrorAlert message={error} onRetry={reloadOverview} />
      ) : loading || !data || !metrics ? (
        <LoadingCard label="Fetching store analytics from FastAPI..." />
      ) : (
        <>
          {data.ordersTotal > data.orders.length ? (
            <p className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs text-amber-800">
              Showing aggregated sales and chart metrics across the most recent{" "}
              {data.orders.length} of {data.ordersTotal} total orders (no dedicated
              analytics endpoint is exposed yet).
            </p>
          ) : null}

          {/* Primary KPI cards */}
          <section aria-label="Key store metrics">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
              <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                  Total Orders
                </p>
                <p className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">
                  {data.ordersTotal}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  All store orders recorded
                </p>
              </article>

              <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                  Today&apos;s Orders
                </p>
                <p className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">
                  {metrics.todaysOrdersCount}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  Placed today (local date)
                </p>
              </article>

              <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                  Realized Revenue
                </p>
                <p className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">
                  {metrics.revenueEntries.length > 0
                    ? metrics.revenueEntries
                        .map(([cur, val]) => formatMoney(val, cur))
                        .join(" · ")
                    : formatMoney(0, "INR")}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {metrics.realizedCount} confirmed, paid, or fulfilled
                  {metrics.pendingEntries.length > 0
                    ? ` · Pending: ${metrics.pendingEntries
                        .map(([cur, val]) => formatMoney(val, cur))
                        .join(", ")}`
                    : ""}
                </p>
              </article>

              <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                  Total Products
                </p>
                <p className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">
                  {data.productsTotal}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {metrics.activeProducts} active in loaded catalog
                </p>
              </article>

              <article className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs font-medium uppercase tracking-wider text-slate-500">
                    Low-Stock Alerts
                  </p>
                  {data.lowStockTotal > 0 ? (
                    <span className="inline-flex h-2 w-2 rounded-full bg-red-600" />
                  ) : null}
                </div>
                <p
                  className={`mt-2 text-2xl font-semibold tabular-nums ${
                    data.lowStockTotal > 0 ? "text-red-600" : "text-slate-900"
                  }`}
                >
                  {data.lowStockTotal}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {metrics.outOfStockCount} out of stock
                </p>
              </article>
            </div>
          </section>

          {/* Sales chart + Top-selling products */}
          <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
            <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs xl:col-span-7">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    Sales &amp; Order Activity
                  </h2>
                  <p className="mt-0.5 text-xs text-slate-500">
                    Computed from real store orders (realized revenue excludes
                    pending, cancelled, and refunded orders).
                  </p>
                </div>
                <Link
                  href="/orders"
                  className="text-xs font-medium text-red-600 hover:text-red-700"
                >
                  View all orders
                </Link>
              </div>

              {metrics.dailySeries.length === 0 ? (
                <div className="mt-5">
                  <EmptyState
                    title="No order history yet"
                    description="The sales chart stays empty until real customer orders exist for this store."
                  />
                </div>
              ) : (
                <figure className="mt-6">
                  <div className="flex h-52 items-end gap-3 border-b border-slate-200 px-2 pb-2">
                    {metrics.dailySeries.map((day) => {
                      const ratio =
                        maxDailyRevenue > 0
                          ? day.realizedRevenue / maxDailyRevenue
                          : 0;
                      const heightPct =
                        day.realizedRevenue > 0
                          ? Math.max(10, Math.round(ratio * 100))
                          : 4;
                      return (
                        <div
                          key={day.dateKey}
                          className="flex min-w-0 flex-1 flex-col items-center justify-end gap-2"
                        >
                          <div className="text-center">
                            <p className="text-[11px] font-medium tabular-nums text-slate-700">
                              {formatMoney(day.realizedRevenue, day.currency)}
                            </p>
                            <p className="text-[10px] tabular-nums text-slate-500">
                              {day.orderCount} ord
                            </p>
                          </div>
                          <div className="flex h-28 w-full max-w-12 items-end">
                            <div
                              style={{ height: `${heightPct}%` }}
                              className={`w-full rounded-t-md transition-all ${
                                day.realizedRevenue > 0
                                  ? "bg-red-600"
                                  : "bg-slate-200"
                              }`}
                            />
                          </div>
                          <span className="truncate text-[11px] font-medium text-slate-600">
                            {day.label}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                  <figcaption className="mt-3 text-xs text-slate-500">
                    Daily breakdown across the latest {metrics.dailySeries.length}{" "}
                    active order date(s).
                  </figcaption>
                </figure>
              )}
            </section>

            <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs xl:col-span-5">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    Top-Selling Products
                  </h2>
                  <p className="mt-0.5 text-xs text-slate-500">
                    Ranked by units in confirmed, paid, or fulfilled orders.
                  </p>
                </div>
                <Link
                  href="/products"
                  className="text-xs font-medium text-red-600 hover:text-red-700"
                >
                  Catalog
                </Link>
              </div>

              {metrics.topProducts.length === 0 ? (
                <div className="mt-5">
                  <EmptyState
                    title="No realized product sales yet"
                    description="Top-selling products appear here once orders reach confirmed, paid, or fulfilled status."
                  />
                </div>
              ) : (
                <ul className="mt-4 divide-y divide-slate-100">
                  {metrics.topProducts.map((item) => (
                    <li
                      key={item.key}
                      className="flex items-center justify-between gap-3 py-3"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-sm font-medium text-slate-900">
                          {item.productName}
                        </p>
                        <p className="truncate font-mono text-xs text-slate-500">
                          SKU: {item.sku}
                        </p>
                      </div>
                      <div className="shrink-0 text-right">
                        <p className="text-sm font-semibold tabular-nums text-slate-900">
                          {formatMoney(item.revenue, item.currency)}
                        </p>
                        <p className="text-xs tabular-nums text-slate-500">
                          {item.unitsSold} sold
                        </p>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          {/* Recent orders & Low stock watchlist */}
          <div className="grid grid-cols-1 gap-6 xl:grid-cols-12">
            <section className="rounded-xl border border-slate-200 bg-white shadow-xs xl:col-span-7">
              <div className="flex items-center justify-between gap-2 border-b border-slate-200 px-5 py-4">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    Recent Orders
                  </h2>
                  <p className="mt-0.5 text-xs text-slate-500">
                    Latest orders placed in this store.
                  </p>
                </div>
                <Link
                  href="/orders"
                  className="text-xs font-medium text-red-600 hover:text-red-700"
                >
                  Manage orders
                </Link>
              </div>

              {data.orders.length === 0 ? (
                <div className="p-5">
                  <EmptyState
                    title="No orders yet"
                    description="Store orders will appear here as soon as customers check out."
                  />
                </div>
              ) : (
                <div
                  tabIndex={0}
                  role="region"
                  aria-labelledby="recent-orders-caption"
                  className="table-wrapper"
                >
                  <table className="data-table responsive-stack-table text-left text-sm">
                    <caption id="recent-orders-caption" className="visually-hidden">
                      Recent orders for connected store
                    </caption>
                    <thead>
                      <tr className="border-b border-slate-200 text-xs font-semibold uppercase tracking-wider text-slate-500">
                        <th scope="col" className="px-5 py-3">
                          Order #
                        </th>
                        <th scope="col" className="px-4 py-3">
                          Customer
                        </th>
                        <th scope="col" className="px-4 py-3">
                          Status
                        </th>
                        <th scope="col" className="px-4 py-3 text-right">
                          Total
                        </th>
                        <th scope="col" className="px-5 py-3 text-right">
                          Placed
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {data.orders.slice(0, 6).map((order) => {
                        const customer = data.customersById[order.customer_id];
                        return (
                          <tr key={order.id} className="hover:bg-slate-50/70">
                            <th
                              scope="row"
                              className="px-5 py-3.5 font-mono text-xs font-semibold text-slate-900"
                            >
                              {order.order_number}
                            </th>
                            <td
                              data-label="Customer"
                              className="px-4 py-3.5 text-slate-700"
                            >
                              {customer?.name ||
                                customer?.phone ||
                                customer?.email ||
                                shortUuid(order.customer_id)}
                            </td>
                            <td data-label="Status" className="px-4 py-3.5">
                              <OrderStatusBadge status={order.status} />
                            </td>
                            <td
                              data-label="Total"
                              className="px-4 py-3.5 text-right font-medium tabular-nums text-slate-900"
                            >
                              {formatMoney(order.total_amount, order.currency)}
                            </td>
                            <td
                              data-label="Placed"
                              className="px-5 py-3.5 text-right text-xs text-slate-500"
                            >
                              {formatDateTime(order.placed_at)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            <section className="rounded-xl border border-slate-200 bg-white shadow-xs xl:col-span-5">
              <div className="flex items-center justify-between gap-2 border-b border-slate-200 px-5 py-4">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    Low-Stock Watchlist
                  </h2>
                  <p className="mt-0.5 text-xs text-slate-500">
                    Products at or below threshold needing restock.
                  </p>
                </div>
                <Link
                  href="/inventory"
                  className="text-xs font-medium text-red-600 hover:text-red-700"
                >
                  Adjust stock
                </Link>
              </div>

              {data.lowStockItems.length === 0 ? (
                <div className="p-5">
                  <EmptyState
                    title="All tracked inventory healthy"
                    description="No inventory records are currently at or below their low-stock threshold."
                  />
                </div>
              ) : (
                <ul className="divide-y divide-slate-100">
                  {data.lowStockItems.slice(0, 6).map((item) => {
                    const product = metrics.productsById[item.product_id];
                    return (
                      <li
                        key={item.id}
                        className="flex items-center justify-between gap-3 px-5 py-3.5"
                      >
                        <div className="min-w-0">
                          <p className="truncate text-sm font-medium text-slate-900">
                            {product ? product.name : shortUuid(item.product_id)}
                          </p>
                          <p className="mt-0.5 text-xs text-slate-500 tabular-nums">
                            {product ? `${product.sku} · ` : ""}
                            Available: {item.available_quantity} (threshold{" "}
                            {item.low_stock_threshold})
                          </p>
                        </div>
                        <StockStatusBadge status={item.stock_status} />
                      </li>
                    );
                  })}
                </ul>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}
