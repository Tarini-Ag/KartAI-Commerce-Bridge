"use client";

import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { ApiError, getInventoryByProduct, getProduct } from "@/lib/api";
import { formatMoney, toNumericAmount } from "@/lib/format";
import type { InventoryItem, Product } from "@/lib/types";
import {
  AlertTriangleIcon,
  CartIcon,
  CloseIcon,
  MinusIcon,
  PlusIcon,
  RefreshIcon,
  TrashIcon,
} from "../Icons";
import { getPlaceholderVisual } from "./placeholderTheme";
import { useStorefront } from "./StorefrontProvider";

interface HydratedCartMeta {
  product: Product | null;
  inventory: InventoryItem | null;
  productMissing: boolean;
  inventoryMissing: boolean;
  error: string | null;
}

export function CartDrawer() {
  const {
    storeState,
    cartEntries,
    cartItemCount,
    cartOpen,
    closeCart,
    setCartQuantity,
    removeFromCart,
    clearCart,
    announce,
  } = useStorefront();

  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const pressedOutsideRef = useRef(false);

  const [metaByProductId, setMetaByProductId] = useState<
    Record<string, HydratedCartMeta>
  >({});
  const [loadingMeta, setLoadingMeta] = useState(false);
  const [refreshTick, setRefreshTick] = useState(0);

  const storeId = storeState.status === "ready" ? storeState.store.store_id : "";

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;

    if (cartOpen && !dialog.open) {
      dialog.returnValue = "";
      dialog.showModal();
    } else if (!cartOpen && dialog.open) {
      dialog.close();
      dialog.returnValue = "";
    }
  }, [cartOpen]);

  const cartProductKey = useMemo(
    () => cartEntries.map((entry) => entry.product_id).sort().join(","),
    [cartEntries]
  );
  const cartProductIds = useMemo(
    () => (cartProductKey ? cartProductKey.split(",") : []),
    [cartProductKey]
  );

  useEffect(() => {
    if (!cartOpen || !storeId || cartProductIds.length === 0) {
      return;
    }

    const controller = new AbortController();
    const productIds = cartProductIds;

    const hydrate = async () => {
      setLoadingMeta(true);
      try {
        const results = await Promise.all(
          productIds.map(async (productId): Promise<[string, HydratedCartMeta]> => {
            try {
              const [prodRes, invRes] = await Promise.allSettled([
                getProduct(storeId, productId, controller.signal),
                getInventoryByProduct(storeId, productId, controller.signal),
              ]);

              let product: Product | null = null;
              let productMissing = false;
              let error: string | null = null;

              if (prodRes.status === "fulfilled") {
                product = prodRes.value;
              } else if (
                prodRes.reason instanceof ApiError &&
                prodRes.reason.status === 404
              ) {
                productMissing = true;
              } else if (
                !(
                  prodRes.reason instanceof DOMException &&
                  prodRes.reason.name === "AbortError"
                )
              ) {
                error =
                  prodRes.reason instanceof Error
                    ? prodRes.reason.message
                    : "Unable to verify product details.";
              }

              let inventory: InventoryItem | null = null;
              let inventoryMissing = false;

              if (invRes.status === "fulfilled") {
                inventory = invRes.value;
              } else if (
                invRes.reason instanceof ApiError &&
                invRes.reason.status === 404
              ) {
                inventoryMissing = true;
              } else if (
                !error &&
                !(
                  invRes.reason instanceof DOMException &&
                  invRes.reason.name === "AbortError"
                )
              ) {
                error =
                  invRes.reason instanceof Error
                    ? invRes.reason.message
                    : "Unable to verify live stock.";
              }

              return [
                productId,
                {
                  product,
                  inventory,
                  productMissing,
                  inventoryMissing,
                  error,
                },
              ];
            } catch (err) {
              return [
                productId,
                {
                  product: null,
                  inventory: null,
                  productMissing: false,
                  inventoryMissing: false,
                  error:
                    err instanceof Error
                      ? err.message
                      : "Unable to verify item.",
                },
              ];
            }
          })
        );

        if (controller.signal.aborted) return;
        const nextMap: Record<string, HydratedCartMeta> = {};
        for (const [id, meta] of results) {
          nextMap[id] = meta;
        }
        setMetaByProductId(nextMap);
      } finally {
        if (!controller.signal.aborted) {
          setLoadingMeta(false);
        }
      }
    };

    void hydrate();

    return () => {
      controller.abort();
    };
  }, [cartOpen, storeId, cartProductIds, refreshTick]);

  const isOutsideDialog = useCallback(
    (event: React.PointerEvent<HTMLDialogElement>) => {
      const dialog = dialogRef.current;
      if (!dialog) return false;
      const rect = dialog.getBoundingClientRect();
      return (
        event.clientX < rect.left ||
        event.clientX > rect.right ||
        event.clientY < rect.top ||
        event.clientY > rect.bottom
      );
    },
    []
  );

  const subtotalByCurrency = useMemo(() => {
    const totals = new Map<string, number>();
    for (const entry of cartEntries) {
      const meta = metaByProductId[entry.product_id];
      const product = meta?.product;
      if (!product || !product.is_active) continue;
      const currency = (product.currency || "INR").toUpperCase();
      const lineTotal = toNumericAmount(product.price) * entry.quantity;
      totals.set(currency, (totals.get(currency) ?? 0) + lineTotal);
    }
    return Array.from(totals.entries());
  }, [cartEntries, metaByProductId]);

  return (
    <dialog
      ref={dialogRef}
      id="storefront-cart-drawer"
      aria-labelledby={titleId}
      className="shop-cart-drawer"
      {...({ closedby: "any" } as Record<string, string>)}
      onCancel={(event) => {
        event.preventDefault();
        closeCart();
      }}
      onClose={() => {
        if (dialogRef.current) {
          dialogRef.current.returnValue = "";
        }
        closeCart();
      }}
      onPointerDown={(event) => {
        pressedOutsideRef.current = isOutsideDialog(event);
      }}
      onPointerUp={(event) => {
        if (pressedOutsideRef.current && isOutsideDialog(event)) {
          closeCart();
        }
        pressedOutsideRef.current = false;
      }}
    >
      <div className="flex min-h-0 flex-1 flex-col bg-white">
        <div className="flex items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
          <div className="min-w-0">
            <h1
              id={titleId}
              className="text-lg font-semibold tracking-tight text-slate-900"
            >
              Shopping Cart
            </h1>
            <p className="mt-0.5 text-xs text-slate-500">
              {cartItemCount === 0
                ? "No items added yet"
                : `${cartItemCount} ${cartItemCount === 1 ? "item" : "items"} · Verified against live store inventory`}
            </p>
          </div>
          <div className="flex items-center gap-1.5">
            {cartEntries.length > 0 ? (
              <button
                type="button"
                onClick={() => setRefreshTick((t) => t + 1)}
                disabled={loadingMeta}
                aria-label="Refresh live prices and stock"
                className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-slate-200 text-slate-600 transition-colors hover:bg-slate-50 hover:text-slate-900 disabled:opacity-50"
              >
                <RefreshIcon
                  className={`h-4 w-4 ${loadingMeta ? "animate-spin" : ""}`}
                />
              </button>
            ) : null}
            <button
              type="button"
              onClick={closeCart}
              aria-label="Close shopping cart"
              autoFocus
              className="inline-flex h-9 w-9 items-center justify-center rounded-lg text-slate-500 transition-colors hover:bg-slate-100 hover:text-slate-900"
            >
              <CloseIcon />
            </button>
          </div>
        </div>

        <div className="shop-scroll-region min-h-0 flex-1 px-5 py-4">
          {cartEntries.length === 0 ? (
            <div className="flex h-full min-h-64 flex-col items-center justify-center rounded-2xl border border-dashed border-slate-200 bg-slate-50/70 px-6 py-10 text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-full bg-white text-slate-400 shadow-xs ring-1 ring-slate-200">
                <CartIcon className="h-5 w-5" />
              </div>
              <p className="mt-4 text-sm font-semibold text-slate-900">
                Your cart is empty
              </p>
              <p className="mt-1 max-w-xs text-xs leading-relaxed text-slate-500">
                Browse the catalogue and add in-stock products to build your
                order.
              </p>
              <button
                type="button"
                onClick={closeCart}
                className="mt-5 inline-flex min-h-10 items-center justify-center rounded-full bg-slate-900 px-5 py-2 text-xs font-semibold text-white transition-colors hover:bg-slate-800"
              >
                Continue Shopping
              </button>
            </div>
          ) : (
            <ul role="list" className="divide-y divide-slate-200">
              {cartEntries.map((entry) => {
                const meta = metaByProductId[entry.product_id];
                const product = meta?.product ?? null;
                const inventory = meta?.inventory ?? null;
                const availableQty = inventory?.available_quantity ?? 0;
                const hasTrackedStock = Boolean(inventory) && !meta?.inventoryMissing;
                const isInactive = product ? !product.is_active : false;
                const isMissing = Boolean(meta?.productMissing);
                const maxAllowed =
                  product && product.is_active && hasTrackedStock
                    ? availableQty
                    : 0;
                const exceedsStock =
                  Boolean(meta) &&
                  !meta.error &&
                  maxAllowed > 0 &&
                  entry.quantity > maxAllowed;
                const unavailable =
                  Boolean(meta) &&
                  !meta.error &&
                  (isMissing || isInactive || !hasTrackedStock || availableQty <= 0);
                const canIncrement =
                  Boolean(meta) &&
                  !meta.error &&
                  maxAllowed > 0 &&
                  entry.quantity < maxAllowed;

                const visual = getPlaceholderVisual(
                  product?.category ?? null,
                  product?.name ?? entry.product_id
                );

                return (
                  <li key={entry.product_id} className="py-4 first:pt-0">
                    <div className="flex gap-3.5">
                      <div
                        aria-hidden="true"
                        className={`flex h-16 w-16 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br ${visual.surfaceClass} border border-slate-200/80 text-xs font-bold tracking-wider text-slate-700`}
                      >
                        {visual.monogram}
                      </div>

                      <div className="min-w-0 flex-1">
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <p className="truncate text-sm font-semibold text-slate-900">
                              {product
                                ? product.name
                                : isMissing
                                  ? "Removed Product"
                                  : loadingMeta
                                    ? "Loading product..."
                                    : "Product unavailable"}
                            </p>
                            {product ? (
                              <p className="mt-0.5 truncate text-xs text-slate-500">
                                {product.category ? `${product.category} · ` : ""}
                                {formatMoney(product.price, product.currency)}{" "}
                                <span className="font-mono text-[11px]">
                                  {product.currency}
                                </span>
                              </p>
                            ) : null}
                          </div>

                          <button
                            type="button"
                            onClick={() => {
                              removeFromCart(entry.product_id);
                              announce(
                                `Removed ${product?.name ?? "item"} from cart.`
                              );
                            }}
                            aria-label={`Remove ${product?.name ?? "item"} from cart`}
                            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-red-50 hover:text-red-600"
                          >
                            <TrashIcon className="h-4 w-4" />
                          </button>
                        </div>

                        {meta?.error ? (
                          <p className="mt-1.5 text-xs text-amber-700">
                            {meta.error}
                          </p>
                        ) : unavailable ? (
                          <div className="mt-2 flex items-center gap-1.5 rounded-lg bg-red-50 px-2.5 py-1.5 text-xs font-medium text-red-700">
                            <AlertTriangleIcon className="h-3.5 w-3.5 shrink-0" />
                            <span>
                              {isMissing
                                ? "This product is no longer in the catalogue."
                                : isInactive
                                  ? "This product is currently inactive."
                                  : !hasTrackedStock
                                    ? "Stock tracking unavailable for this item."
                                    : "Currently out of stock."}
                            </span>
                          </div>
                        ) : exceedsStock ? (
                          <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-amber-50 px-2.5 py-1.5 text-xs text-amber-900">
                            <span>Only {maxAllowed} available now.</span>
                            <button
                              type="button"
                              onClick={() => {
                                setCartQuantity(
                                  entry.product_id,
                                  maxAllowed,
                                  maxAllowed
                                );
                                announce(
                                  `Adjusted ${product?.name ?? "item"} quantity to ${maxAllowed}.`
                                );
                              }}
                              className="font-semibold underline underline-offset-2 hover:text-amber-950"
                            >
                              Adjust to {maxAllowed}
                            </button>
                          </div>
                        ) : inventory ? (
                          <p className="mt-1 text-xs text-slate-500">
                            {inventory.available_quantity} available in stock
                          </p>
                        ) : null}

                        <div className="mt-3 flex items-center justify-between gap-3">
                          <div className="inline-flex items-center rounded-full border border-slate-200 bg-slate-50 p-0.5">
                            <button
                              type="button"
                              onClick={() => {
                                setCartQuantity(
                                  entry.product_id,
                                  entry.quantity - 1,
                                  maxAllowed > 0 ? maxAllowed : undefined
                                );
                                announce(
                                  entry.quantity <= 1
                                    ? `Removed ${product?.name ?? "item"} from cart.`
                                    : `Decreased ${product?.name ?? "item"} quantity to ${entry.quantity - 1}.`
                                );
                              }}
                              aria-label={`Decrease quantity of ${product?.name ?? "item"}`}
                              className="inline-flex h-8 w-8 items-center justify-center rounded-full text-slate-700 transition-colors hover:bg-white"
                            >
                              <MinusIcon className="h-3.5 w-3.5" />
                            </button>
                            <span
                              aria-label="Quantity"
                              className="min-w-8 text-center text-xs font-semibold tabular-nums text-slate-900"
                            >
                              {entry.quantity}
                            </span>
                            <button
                              type="button"
                              disabled={!canIncrement}
                              onClick={() => {
                                setCartQuantity(
                                  entry.product_id,
                                  entry.quantity + 1,
                                  maxAllowed
                                );
                                announce(
                                  `Increased ${product?.name ?? "item"} quantity to ${entry.quantity + 1}.`
                                );
                              }}
                              aria-label={`Increase quantity of ${product?.name ?? "item"}`}
                              className="inline-flex h-8 w-8 items-center justify-center rounded-full text-slate-700 transition-colors hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
                            >
                              <PlusIcon className="h-3.5 w-3.5" />
                            </button>
                          </div>

                          <p className="text-sm font-semibold tabular-nums text-slate-900">
                            {product
                              ? formatMoney(
                                  toNumericAmount(product.price) * entry.quantity,
                                  product.currency
                                )
                              : "—"}
                          </p>
                        </div>
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        {cartEntries.length > 0 ? (
          <div className="border-t border-slate-200 bg-slate-50 px-5 py-4">
            <div className="space-y-1.5">
              {subtotalByCurrency.length > 0 ? (
                subtotalByCurrency.map(([currency, total]) => (
                  <div
                    key={currency}
                    className="flex items-center justify-between text-sm"
                  >
                    <span className="font-medium text-slate-600">
                      Estimated subtotal ({currency})
                    </span>
                    <span className="text-base font-bold tabular-nums text-slate-900">
                      {formatMoney(total, currency)}
                    </span>
                  </div>
                ))
              ) : (
                <div className="flex items-center justify-between text-sm">
                  <span className="font-medium text-slate-600">
                    Estimated subtotal
                  </span>
                  <span className="font-semibold text-slate-900">—</span>
                </div>
              )}
              <p className="text-xs text-slate-500">
                Final order totals and inventory reservation are verified server-side
                at checkout.
              </p>
            </div>

            <div className="mt-4 flex flex-col gap-2">
              <Link
                href="/shop/checkout"
                onClick={closeCart}
                className="inline-flex min-h-11 w-full items-center justify-center rounded-full bg-slate-900 px-4 py-2.5 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-slate-800"
              >
                Proceed to Checkout
              </Link>
              <div className="flex items-center justify-between gap-3 pt-1">
                <button
                  type="button"
                  onClick={closeCart}
                  className="text-xs font-medium text-slate-600 hover:text-slate-900"
                >
                  Continue shopping
                </button>
                <button
                  type="button"
                  onClick={() => {
                    clearCart();
                    announce("Cleared all items from cart.");
                  }}
                  className="text-xs font-medium text-red-600 hover:text-red-700"
                >
                  Clear cart
                </button>
              </div>
            </div>
          </div>
        ) : null}
      </div>
    </dialog>
  );
}
