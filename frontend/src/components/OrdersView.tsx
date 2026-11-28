"use client";

import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  ApiError,
  getCustomer,
  getOrder,
  listCustomers,
  listOrders,
  updateOrder,
} from "@/lib/api";
import {
  formatDateTime,
  formatMoney,
  getOrderStatusLabel,
  shortUuid,
} from "@/lib/format";
import {
  ALLOWED_ORDER_STATUS_TRANSITIONS,
  CANCELLABLE_ORDER_STATUSES,
  type Customer,
  type Order,
  type OrderStatus,
} from "@/lib/types";
import { SearchIcon } from "./Icons";
import { ModalDialog } from "./ModalDialog";
import { useStoreContext } from "./StoreProvider";
import {
  EmptyState,
  ErrorAlert,
  LoadingCard,
  OrderStatusBadge,
  PageHeader,
  PaginationBar,
  StoreRequiredCard,
} from "./UiPrimitives";

const PAGE_SIZE = 20;

const ALL_STATUSES: OrderStatus[] = [
  "pending",
  "confirmed",
  "paid",
  "fulfilled",
  "cancelled",
  "refunded",
];

function getPaymentStatusInfo(status: OrderStatus): {
  label: string;
  badgeClass: string;
} {
  switch (status) {
    case "paid":
    case "fulfilled":
      return {
        label: "Paid",
        badgeClass: "bg-emerald-50 text-emerald-700 ring-emerald-600/20",
      };
    case "refunded":
      return {
        label: "Refunded",
        badgeClass: "bg-slate-100 text-slate-700 ring-slate-500/20",
      };
    case "cancelled":
      return {
        label: "Cancelled",
        badgeClass: "bg-red-50 text-red-700 ring-red-600/20",
      };
    case "pending":
    case "confirmed":
      return {
        label: "Awaiting Payment",
        badgeClass: "bg-amber-50 text-amber-800 ring-amber-600/25",
      };
  }
}

export function OrdersView() {
  const { storeId, hydrated } = useStoreContext();

  const [orders, setOrders] = useState<Order[]>([]);
  const [customersById, setCustomersById] = useState<Record<string, Customer>>(
    {}
  );
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(0);
  const [page, setPage] = useState(1);

  const [statusFilter, setStatusFilter] = useState<OrderStatus | "all">("all");
  const [searchDraft, setSearchDraft] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");

  const [resolvedKey, setResolvedKey] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const queryKey = storeId
    ? `${storeId}:${statusFilter}:${appliedSearch}:${page}:${refreshTick}`
    : "";
  const loading = Boolean(hydrated && storeId && resolvedKey !== queryKey);

  // Order details modal
  const [selectedOrder, setSelectedOrder] = useState<Order | null>(null);
  const [selectedCustomer, setSelectedCustomer] = useState<Customer | null>(
    null
  );
  const [notesDraft, setNotesDraft] = useState("");
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [updatingOrder, setUpdatingOrder] = useState(false);
  const detailRequestSeqRef = useRef(0);

  // Explicit confirmation for cancellation (restores inventory)
  const [pendingCancel, setPendingCancel] = useState<Order | null>(null);

  const searchId = useId();
  const statusSelectId = useId();

  useEffect(() => {
    if (!hydrated || !storeId) return;
    const controller = new AbortController();
    const activeKey = `${storeId}:${statusFilter}:${appliedSearch}:${page}:${refreshTick}`;

    Promise.all([
      listOrders(
        {
          storeId,
          status: statusFilter === "all" ? undefined : statusFilter,
          search: appliedSearch || undefined,
          page,
          pageSize: PAGE_SIZE,
        },
        controller.signal
      ),
      listCustomers({ storeId, page: 1, pageSize: 100 }, controller.signal),
    ])
      .then(async ([ordersRes, customersRes]) => {
        if (controller.signal.aborted) return;
        const map: Record<string, Customer> = {};
        for (const c of customersRes.items) {
          map[c.id] = c;
        }
        const missingCustomerIds = Array.from(
          new Set(
            ordersRes.items
              .map((o) => o.customer_id)
              .filter((cid) => !map[cid])
          )
        );
        if (missingCustomerIds.length > 0) {
          const fetched = await Promise.all(
            missingCustomerIds.map((cid) =>
              getCustomer(storeId, cid, controller.signal).catch(() => null)
            )
          );
          if (controller.signal.aborted) return;
          for (const c of fetched) {
            if (c) map[c.id] = c;
          }
        }

        setError(null);
        setOrders(ordersRes.items);
        setTotal(ordersRes.total);
        setTotalPages(ordersRes.total_pages);
        setCustomersById(map);
        setResolvedKey(activeKey);
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiError ? err.message : "Failed to load orders."
        );
        setResolvedKey(activeKey);
      });

    return () => {
      controller.abort();
    };
  }, [hydrated, storeId, statusFilter, appliedSearch, page, refreshTick]);

  const reloadOrders = useCallback(() => {
    setRefreshTick((t) => t + 1);
  }, []);

  const closeOrderDetail = useCallback(() => {
    if (updatingOrder) return;
    detailRequestSeqRef.current += 1;
    setDetailLoading(false);
    setPendingCancel(null);
    setSelectedOrder(null);
  }, [updatingOrder]);

  const openOrderDetail = async (order: Order) => {
    if (!storeId) return;
    const reqId = ++detailRequestSeqRef.current;
    setSelectedOrder(order);
    setSelectedCustomer(customersById[order.customer_id] ?? null);
    setNotesDraft(order.notes ?? "");
    setDetailError(null);
    setDetailLoading(true);
    try {
      const [freshOrder, freshCustomer] = await Promise.all([
        getOrder(storeId, order.id),
        getCustomer(storeId, order.customer_id).catch(() => null),
      ]);
      if (detailRequestSeqRef.current !== reqId) return;
      setSelectedOrder(freshOrder);
      setSelectedCustomer(freshCustomer);
      setNotesDraft(freshOrder.notes ?? "");
    } catch (err) {
      if (detailRequestSeqRef.current !== reqId) return;
      setDetailError(
        err instanceof ApiError ? err.message : "Failed to refresh order."
      );
    } finally {
      if (detailRequestSeqRef.current === reqId) {
        setDetailLoading(false);
      }
    }
  };

  const applyOrderStatus = async (order: Order, nextStatus: OrderStatus) => {
    if (!storeId) return;
    setUpdatingOrder(true);
    setDetailError(null);
    try {
      const updated = await updateOrder(storeId, order.id, {
        status: nextStatus,
      });
      setSelectedOrder((prev) => (prev?.id === updated.id ? updated : prev));
      setPendingCancel(null);
      setStatusMessage(
        `Order ${updated.order_number} transitioned to ${getOrderStatusLabel(
          updated.status
        )}${
          updated.status === "cancelled" &&
          CANCELLABLE_ORDER_STATUSES.has(order.status)
            ? " (reserved stock restored)."
            : "."
        }`
      );
      reloadOrders();
    } catch (err) {
      const msg =
        err instanceof ApiError ? err.message : "Failed to update order status.";
      setDetailError(msg);
      setPendingCancel(null);
    } finally {
      setUpdatingOrder(false);
    }
  };

  const handleSaveNotes = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!storeId || !selectedOrder) return;
    setUpdatingOrder(true);
    setDetailError(null);
    try {
      const updated = await updateOrder(storeId, selectedOrder.id, {
        notes: notesDraft.trim() || null,
      });
      setSelectedOrder(updated);
      setNotesDraft(updated.notes ?? "");
      setStatusMessage(`Updated notes on order ${updated.order_number}.`);
      reloadOrders();
    } catch (err) {
      setDetailError(
        err instanceof ApiError ? err.message : "Failed to save order notes."
      );
    } finally {
      setUpdatingOrder(false);
    }
  };

  const handleSearchSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setPage(1);
    setAppliedSearch(searchDraft.trim());
  };

  const validTransitions = selectedOrder
    ? ALLOWED_ORDER_STATUS_TRANSITIONS[selectedOrder.status] ?? []
    : [];

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Orders"
        description="Inspect store orders, customer details, line items, and valid status transitions."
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
        <StoreRequiredCard sectionName="Orders" />
      ) : (
        <>
          <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
            <search>
              <form
                onSubmit={handleSearchSubmit}
                className="grid grid-cols-1 gap-3 md:grid-cols-12 md:items-end"
              >
                <div className="md:col-span-6">
                  <label
                    htmlFor={searchId}
                    className="block text-xs font-medium text-slate-600"
                  >
                    Search by order number
                  </label>
                  <div className="relative mt-1">
                    <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                    <input
                      id={searchId}
                      name="search"
                      type="search"
                      value={searchDraft}
                      onChange={(e) => setSearchDraft(e.target.value)}
                      placeholder="e.g. ORD-2026"
                      className="block min-h-10 w-full rounded-lg border border-slate-300 bg-white pl-9 pr-3 font-mono text-sm text-slate-900 placeholder:font-sans placeholder:text-slate-400 focus:border-red-600"
                    />
                  </div>
                </div>

                <div className="md:col-span-4">
                  <label
                    htmlFor={statusSelectId}
                    className="block text-xs font-medium text-slate-600"
                  >
                    Order status
                  </label>
                  <select
                    id={statusSelectId}
                    name="status"
                    value={statusFilter}
                    onChange={(e) => {
                      setPage(1);
                      setStatusFilter(e.target.value as OrderStatus | "all");
                    }}
                    className="mt-1 block min-h-10 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900 focus:border-red-600"
                  >
                    <option value="all">All statuses</option>
                    {ALL_STATUSES.map((st) => (
                      <option key={st} value={st}>
                        {getOrderStatusLabel(st)}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="flex gap-2 md:col-span-2">
                  <button
                    type="submit"
                    className="min-h-10 flex-1 rounded-lg bg-slate-900 px-3.5 py-2 text-sm font-medium text-white hover:bg-slate-800"
                  >
                    Filter
                  </button>
                  {appliedSearch || statusFilter !== "all" ? (
                    <button
                      type="button"
                      onClick={() => {
                        setSearchDraft("");
                        setAppliedSearch("");
                        setStatusFilter("all");
                        setPage(1);
                      }}
                      className="min-h-10 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      Reset
                    </button>
                  ) : null}
                </div>
              </form>
            </search>
          </section>

          {error ? (
            <ErrorAlert message={error} onRetry={reloadOrders} />
          ) : loading ? (
            <LoadingCard label="Loading store orders..." />
          ) : orders.length === 0 ? (
            <EmptyState
              title="No matching orders"
              description={
                appliedSearch || statusFilter !== "all"
                  ? "No orders match the active order number search or status filter."
                  : "This store has no orders yet. Real orders placed via channels or checkout will appear here."
              }
            />
          ) : (
            <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
              <div
                tabIndex={0}
                role="region"
                aria-labelledby="orders-table-caption"
                className="table-wrapper"
              >
                <table className="data-table responsive-stack-table text-left text-sm">
                  <caption id="orders-table-caption" className="visually-hidden">
                    Store orders
                  </caption>
                  <thead>
                    <tr className="border-b border-slate-200 text-xs font-semibold uppercase tracking-wider text-slate-500">
                      <th scope="col" className="px-5 py-3.5">
                        Order #
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        Customer
                      </th>
                      <th scope="col" className="px-4 py-3.5 text-right">
                        Items
                      </th>
                      <th scope="col" className="px-4 py-3.5 text-right">
                        Total
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        Status
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        Placed At
                      </th>
                      <th scope="col" className="px-5 py-3.5 text-right">
                        Actions
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {orders.map((order) => {
                      const customer = customersById[order.customer_id];
                      const itemUnits = order.items.reduce(
                        (sum, item) => sum + item.quantity,
                        0
                      );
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
                            <div>
                              <p className="font-medium text-slate-900">
                                {customer?.name ||
                                  customer?.phone ||
                                  customer?.email ||
                                  shortUuid(order.customer_id)}
                              </p>
                              {customer?.name && (customer.phone || customer.email) ? (
                                <p className="text-xs text-slate-500">
                                  {customer.phone || customer.email}
                                </p>
                              ) : null}
                            </div>
                          </td>
                          <td
                            data-label="Items"
                            className="px-4 py-3.5 text-right tabular-nums text-slate-600"
                          >
                            {itemUnits} ({order.items.length} SKU
                            {order.items.length === 1 ? "" : "s"})
                          </td>
                          <td
                            data-label="Total"
                            className="px-4 py-3.5 text-right font-semibold tabular-nums text-slate-900"
                          >
                            {formatMoney(order.total_amount, order.currency)}
                          </td>
                          <td data-label="Status" className="px-4 py-3.5">
                            <OrderStatusBadge status={order.status} />
                          </td>
                          <td
                            data-label="Placed At"
                            className="px-4 py-3.5 text-xs text-slate-500"
                          >
                            {formatDateTime(order.placed_at)}
                          </td>
                          <td
                            data-actions="true"
                            className="px-5 py-3.5 text-right"
                          >
                            <button
                              type="button"
                              onClick={() => void openOrderDetail(order)}
                              aria-label={`Inspect order ${order.order_number}`}
                              className="min-h-8 rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                            >
                              Details
                            </button>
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

      {/* Order Detail Dialog */}
      <ModalDialog
        open={selectedOrder !== null}
        onClose={closeOrderDetail}
        title={
          selectedOrder
            ? `Order ${selectedOrder.order_number}`
            : "Order Details"
        }
        subtitle={
          selectedOrder
            ? `Created ${formatDateTime(selectedOrder.created_at)} · Placed ${formatDateTime(selectedOrder.placed_at)}${detailLoading ? " · Syncing..." : ""}`
            : undefined
        }
        wide
      >
        {selectedOrder ? (
          <div className="space-y-6">
            {detailError ? <ErrorAlert message={detailError} /> : null}

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <p className="text-xs font-medium text-slate-500">Order Status</p>
                <div className="mt-1.5">
                  <OrderStatusBadge status={selectedOrder.status} />
                </div>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <p className="text-xs font-medium text-slate-500">
                  Payment Status
                </p>
                <div className="mt-1.5">
                  {(() => {
                    const payment = getPaymentStatusInfo(selectedOrder.status);
                    return (
                      <span
                        className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${payment.badgeClass}`}
                      >
                        {payment.label}
                      </span>
                    );
                  })()}
                </div>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <p className="text-xs font-medium text-slate-500">Order Total</p>
                <p className="mt-1 text-lg font-semibold tabular-nums text-slate-900">
                  {formatMoney(
                    selectedOrder.total_amount,
                    selectedOrder.currency
                  )}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <p className="text-xs font-medium text-slate-500">Customer</p>
                <p className="mt-1 text-sm font-semibold text-slate-900">
                  {selectedCustomer?.name || "Unnamed Customer"}
                </p>
                <p className="mt-0.5 text-xs text-slate-600">
                  {selectedCustomer?.phone ||
                    selectedCustomer?.email ||
                    shortUuid(selectedOrder.customer_id)}
                </p>
              </div>
            </div>

            {selectedCustomer ? (
              <div className="rounded-lg border border-slate-200 bg-white p-4">
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Customer Identifiers
                </h2>
                <dl className="mt-2.5 grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
                  <div>
                    <dt className="text-slate-500">Phone</dt>
                    <dd className="font-mono text-slate-800">
                      {selectedCustomer.phone || "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">Email</dt>
                    <dd className="text-slate-800">
                      {selectedCustomer.email || "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">WhatsApp ID</dt>
                    <dd className="font-mono text-slate-800">
                      {selectedCustomer.whatsapp_id || "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-slate-500">Instagram ID</dt>
                    <dd className="font-mono text-slate-800">
                      {selectedCustomer.instagram_id || "—"}
                    </dd>
                  </div>
                </dl>
              </div>
            ) : null}

            {/* Line Items */}
            <div>
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Order Line Items
              </h2>
              <div className="mt-2 overflow-x-auto rounded-lg border border-slate-200">
                <table className="w-full border-collapse text-left text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                    <tr>
                      <th scope="col" className="px-4 py-2.5">
                        Product
                      </th>
                      <th scope="col" className="px-3 py-2.5">
                        SKU
                      </th>
                      <th scope="col" className="px-3 py-2.5 text-right">
                        Unit Price
                      </th>
                      <th scope="col" className="px-3 py-2.5 text-right">
                        Qty
                      </th>
                      <th scope="col" className="px-4 py-2.5 text-right">
                        Line Total
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {selectedOrder.items.map((item) => (
                      <tr key={item.id}>
                        <td className="px-4 py-2.5 font-medium text-slate-900">
                          {item.product_name}
                        </td>
                        <td className="px-3 py-2.5 font-mono text-xs text-slate-600">
                          {item.sku}
                        </td>
                        <td className="px-3 py-2.5 text-right tabular-nums text-slate-700">
                          {formatMoney(item.unit_price, selectedOrder.currency)}
                        </td>
                        <td className="px-3 py-2.5 text-right tabular-nums text-slate-700">
                          {item.quantity}
                        </td>
                        <td className="px-4 py-2.5 text-right font-semibold tabular-nums text-slate-900">
                          {formatMoney(item.line_total, selectedOrder.currency)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* Allowed status transitions */}
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Order Status Actions
              </h2>
              {validTransitions.length === 0 ? (
                <p className="mt-1.5 text-xs text-slate-600">
                  This order is in a terminal status (
                  {getOrderStatusLabel(selectedOrder.status)}). No further
                  status transitions are permitted by the backend.
                </p>
              ) : (
                <div className="mt-3 flex flex-wrap gap-2">
                  {validTransitions.map((nextStatus) => {
                    const isCancel = nextStatus === "cancelled";
                    const isRefund = nextStatus === "refunded";
                    return (
                      <button
                        key={nextStatus}
                        type="button"
                        disabled={updatingOrder}
                        onClick={() => {
                          if (isCancel) {
                            setPendingCancel(selectedOrder);
                          } else {
                            void applyOrderStatus(selectedOrder, nextStatus);
                          }
                        }}
                        className={`min-h-9 rounded-lg px-3.5 py-1.5 text-xs font-medium transition-colors disabled:opacity-50 ${
                          isCancel
                            ? "border border-red-200 bg-red-50 text-red-700 hover:bg-red-100"
                            : isRefund
                              ? "border border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
                              : "bg-red-600 text-white hover:bg-red-700"
                        }`}
                      >
                        Mark as {getOrderStatusLabel(nextStatus)}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Order Notes */}
            <form onSubmit={handleSaveNotes} className="space-y-2.5">
              <label
                htmlFor="order-notes"
                className="block text-xs font-semibold uppercase tracking-wider text-slate-500"
              >
                Seller Notes
              </label>
              <textarea
                id="order-notes"
                name="notes"
                rows={2}
                maxLength={5000}
                value={notesDraft}
                onChange={(e) => setNotesDraft(e.target.value)}
                placeholder="Add fulfillment or delivery notes..."
                className="block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-red-600"
              />
              <div className="flex justify-end">
                <button
                  type="submit"
                  disabled={updatingOrder}
                  className="min-h-9 rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-60"
                >
                  {updatingOrder ? "Saving..." : "Save Notes"}
                </button>
              </div>
            </form>

            <dl className="grid grid-cols-1 gap-2 border-t border-slate-200 pt-3 text-xs text-slate-500 sm:grid-cols-3">
              <div>
                <dt className="font-medium text-slate-600">Created At</dt>
                <dd>{formatDateTime(selectedOrder.created_at)}</dd>
              </div>
              <div>
                <dt className="font-medium text-slate-600">Placed At</dt>
                <dd>{formatDateTime(selectedOrder.placed_at)}</dd>
              </div>
              <div>
                <dt className="font-medium text-slate-600">Updated At</dt>
                <dd>{formatDateTime(selectedOrder.updated_at)}</dd>
              </div>
            </dl>
          </div>
        ) : null}
      </ModalDialog>

      {/* Cancel Order Confirmation */}
      <ModalDialog
        open={pendingCancel !== null}
        onClose={() => !updatingOrder && setPendingCancel(null)}
        title="Confirm Order Cancellation"
        subtitle={
          pendingCancel ? `Order ${pendingCancel.order_number}` : undefined
        }
      >
        {pendingCancel ? (
          <div className="space-y-4">
            <p className="text-sm leading-relaxed text-slate-700">
              Cancelling order{" "}
              <span className="font-mono font-semibold text-slate-900">
                {pendingCancel.order_number}
              </span>{" "}
              is irreversible. The backend will automatically restore line-item
              quantities back into store inventory once.
            </p>
            <div className="flex justify-end gap-2.5 border-t border-slate-200 pt-4">
              <button
                type="button"
                autoFocus
                disabled={updatingOrder}
                onClick={() => setPendingCancel(null)}
                className="min-h-10 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Keep Order
              </button>
              <button
                type="button"
                disabled={updatingOrder}
                onClick={() =>
                  void applyOrderStatus(pendingCancel, "cancelled")
                }
                className="min-h-10 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-60"
              >
                {updatingOrder ? "Cancelling..." : "Cancel Order"}
              </button>
            </div>
          </div>
        ) : null}
      </ModalDialog>
    </div>
  );
}
