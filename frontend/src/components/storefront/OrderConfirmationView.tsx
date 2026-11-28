"use client";

import React, { useMemo } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { formatDateTime, formatMoney } from "@/lib/format";
import { LoadingCard, OrderStatusBadge } from "../UiPrimitives";
import { useStorefront } from "./StorefrontProvider";

export function OrderConfirmationView() {
  const params = useParams<{ orderNumber: string }>();
  const { hydrated, getConfirmedOrder } = useStorefront();

  const orderNumber = useMemo(() => {
    const raw = params?.orderNumber ?? "";
    try {
      return decodeURIComponent(raw);
    } catch {
      return raw;
    }
  }, [params?.orderNumber]);

  const confirmation = useMemo(() => {
    if (!hydrated || !orderNumber) return null;
    return getConfirmedOrder(orderNumber);
  }, [hydrated, orderNumber, getConfirmedOrder]);

  if (!hydrated) {
    return <LoadingCard label="Loading order confirmation..." />;
  }

  if (!confirmation) {
    return (
      <section className="mx-auto max-w-xl rounded-2xl border border-stone-200 bg-white p-8 text-center shadow-xs">
        <span className="inline-flex items-center rounded-full bg-amber-50 px-3 py-1 text-xs font-semibold text-amber-800 ring-1 ring-inset ring-amber-600/20">
          Confirmation Unavailable
        </span>
        <h1 className="mt-4 text-xl font-bold tracking-tight text-slate-900">
          Order {orderNumber || "Submitted"}
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-slate-600">
          Your order was submitted, but confirmation details are unavailable in
          this browser session. To protect your privacy, order confirmations are
          kept only for the active session and a new order will not be created
          automatically.
        </p>
        <Link
          href="/shop"
          className="mt-6 inline-flex min-h-10 items-center justify-center rounded-full bg-slate-900 px-6 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-slate-800"
        >
          Return to Shop
        </Link>
      </section>
    );
  }

  return (
    <section className="mx-auto w-full max-w-2xl space-y-6">
      <div className="rounded-2xl border border-emerald-200 bg-gradient-to-br from-emerald-50/80 via-white to-white p-6 shadow-xs sm:p-8">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-emerald-700">
              Order Confirmed
            </p>
            <h1 className="mt-1.5 font-mono text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
              {confirmation.order_number}
            </h1>
            {confirmation.placed_at ? (
              <p className="mt-1 text-xs text-slate-600">
                Placed on {formatDateTime(confirmation.placed_at)}
              </p>
            ) : null}
          </div>

          <OrderStatusBadge status={confirmation.status} />
        </div>

        <div className="mt-6 rounded-xl border border-stone-200 bg-white">
          <div className="border-b border-stone-200 px-4 py-3 sm:px-5">
            <h2 className="text-sm font-semibold text-slate-900">
              Items Ordered
            </h2>
          </div>
          <ul role="list" className="divide-y divide-stone-200">
            {confirmation.items.map((item, idx) => (
              <li
                key={`${item.product_id ?? item.sku}-${idx}`}
                className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-5"
              >
                <div className="min-w-0">
                  <p className="truncate text-sm font-semibold text-slate-900">
                    {item.product_name}
                  </p>
                  <p className="mt-0.5 text-xs text-slate-500">
                    SKU: <span className="font-mono">{item.sku}</span> · Qty{" "}
                    <span className="font-semibold tabular-nums text-slate-700">
                      {item.quantity}
                    </span>{" "}
                    × {formatMoney(item.unit_price, confirmation.currency)}
                  </p>
                </div>
                <p className="text-sm font-semibold tabular-nums text-slate-900">
                  {formatMoney(item.line_total, confirmation.currency)}
                </p>
              </li>
            ))}
          </ul>
          <div className="flex items-center justify-between gap-3 border-t border-stone-200 bg-stone-50 px-4 py-4 sm:px-5">
            <span className="text-sm font-semibold text-slate-700">
              Total ({confirmation.currency})
            </span>
            <span className="text-lg font-bold tabular-nums text-slate-900">
              {formatMoney(confirmation.total_amount, confirmation.currency)}
            </span>
          </div>
        </div>

        <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs text-slate-500">
            Save your order number{" "}
            <span className="font-mono font-semibold text-slate-700">
              {confirmation.order_number}
            </span>{" "}
            for reference.
          </p>
          <Link
            href="/shop"
            className="inline-flex min-h-10 items-center justify-center rounded-full bg-slate-900 px-6 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-slate-800"
          >
            Back to Shop
          </Link>
        </div>
      </div>
    </section>
  );
}
