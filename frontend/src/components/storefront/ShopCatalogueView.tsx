"use client";

import React, { useCallback, useEffect, useId, useMemo, useState } from "react";
import {
  ApiError,
  getInventoryByProduct,
  listInventory,
  listProducts,
} from "@/lib/api";
import { formatMoney, toNumericAmount } from "@/lib/format";
import type { InventoryItem, Product } from "@/lib/types";
import {
  CartIcon,
  MinusIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
  StoreIcon,
} from "../Icons";
import {
  EmptyState,
  ErrorAlert,
  LoadingCard,
  PaginationBar,
  StockStatusBadge,
} from "../UiPrimitives";
import { getPlaceholderVisual } from "./placeholderTheme";
import { useStorefront } from "./StorefrontProvider";

const PAGE_SIZE = 24;

type InventoryLookup =
  | { status: "tracked"; item: InventoryItem }
  | { status: "untracked" }
  | { status: "error"; message: string };

function parsePriceInput(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  if (!Number.isFinite(parsed) || parsed < 0) return null;
  return parsed;
}

export function ShopCatalogueView() {
  const {
    storeState,
    retryStore,
    getCartQuantity,
    addToCart,
    setCartQuantity,
    openCart,
    announce,
  } = useStorefront();

  const storeId = storeState.status === "ready" ? storeState.store.store_id : "";

  const [products, setProducts] = useState<Product[]>([]);
  const [inventoryByProductId, setInventoryByProductId] = useState<
    Record<string, InventoryLookup>
  >({});
  const [categoriesByStore, setCategoriesByStore] = useState<
    Record<string, string[]>
  >({});
  const knownCategories = useMemo(
    () => (storeId ? categoriesByStore[storeId] ?? [] : []),
    [categoriesByStore, storeId]
  );
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(0);
  const [page, setPage] = useState(1);

  const [searchDraft, setSearchDraft] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [selectedCategory, setSelectedCategory] = useState("");
  const [minPriceDraft, setMinPriceDraft] = useState("");
  const [maxPriceDraft, setMaxPriceDraft] = useState("");

  const [resolvedKey, setResolvedKey] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const searchInputId = useId();
  const categorySelectId = useId();
  const minPriceInputId = useId();
  const maxPriceInputId = useId();

  const queryKey = storeId
    ? `${storeId}:${appliedSearch}:${selectedCategory}:${page}:${refreshTick}`
    : "";
  const loading = Boolean(storeId && resolvedKey !== queryKey);

  useEffect(() => {
    if (!storeId) return;
    const controller = new AbortController();
    const activeKey = `${storeId}:${appliedSearch}:${selectedCategory}:${page}:${refreshTick}`;

    Promise.all([
      listProducts(
        {
          storeId,
          search: appliedSearch || undefined,
          category: selectedCategory || undefined,
          isActive: true,
          page,
          pageSize: PAGE_SIZE,
        },
        controller.signal
      ),
      listInventory(
        {
          storeId,
          page: 1,
          pageSize: 100,
        },
        controller.signal
      ),
    ])
      .then(async ([prodRes, invRes]) => {
        if (controller.signal.aborted) return;

        const activeProducts = prodRes.items.filter((item) => item.is_active);
        const invMap: Record<string, InventoryLookup> = {};
        for (const inv of invRes.items) {
          invMap[inv.product_id] = { status: "tracked", item: inv };
        }

        // If inventory exceeds page_size=100, fetch live inventory only for visible products
        // not present in the first inventory page without crawling the entire database.
        if (invRes.total_pages > 1) {
          const missingProducts = activeProducts.filter(
            (product) => !invMap[product.id]
          );
          if (missingProducts.length > 0) {
            const extraLookups = await Promise.allSettled(
              missingProducts.map((product) =>
                getInventoryByProduct(storeId, product.id, controller.signal)
              )
            );
            if (controller.signal.aborted) return;

            missingProducts.forEach((product, idx) => {
              const result = extraLookups[idx];
              if (result.status === "fulfilled") {
                invMap[product.id] = { status: "tracked", item: result.value };
              } else if (
                result.reason instanceof ApiError &&
                result.reason.status === 404
              ) {
                invMap[product.id] = { status: "untracked" };
              } else {
                invMap[product.id] = {
                  status: "error",
                  message:
                    result.reason instanceof Error
                      ? result.reason.message
                      : "Unable to check stock.",
                };
              }
            });
          }
        }

        setProducts(activeProducts);
        setInventoryByProductId(invMap);
        setTotal(prodRes.total);
        setTotalPages(prodRes.total_pages);
        setError(null);
        setResolvedKey(activeKey);

        const discovered = activeProducts
          .map((item) => item.category?.trim())
          .filter((value): value is string => Boolean(value));
        if (discovered.length > 0) {
          setCategoriesByStore((prev) => ({
            ...prev,
            [storeId]: Array.from(
              new Set([...(prev[storeId] ?? []), ...discovered])
            ).sort((a, b) => a.localeCompare(b)),
          }));
        }
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setError(
          err instanceof Error ? err.message : "Unable to load product catalogue."
        );
        setResolvedKey(activeKey);
      });

    return () => {
      controller.abort();
    };
  }, [storeId, appliedSearch, selectedCategory, page, refreshTick]);

  const minPrice = useMemo(
    () => parsePriceInput(minPriceDraft),
    [minPriceDraft]
  );
  const maxPrice = useMemo(
    () => parsePriceInput(maxPriceDraft),
    [maxPriceDraft]
  );
  const invalidPriceRange =
    minPrice !== null && maxPrice !== null && minPrice > maxPrice;

  const filteredProducts = useMemo(() => {
    if (invalidPriceRange) return [];
    return products.filter((product) => {
      if (!product.is_active) return false;
      const numericPrice = toNumericAmount(product.price);
      if (minPrice !== null && numericPrice < minPrice) return false;
      if (maxPrice !== null && numericPrice > maxPrice) return false;
      return true;
    });
  }, [products, minPrice, maxPrice, invalidPriceRange]);

  const hasPriceFilter = minPrice !== null || maxPrice !== null;
  const hasAnyFilter =
    Boolean(appliedSearch) ||
    Boolean(selectedCategory) ||
    Boolean(minPriceDraft.trim()) ||
    Boolean(maxPriceDraft.trim());

  const handleClearFilters = useCallback(() => {
    setSearchDraft("");
    setAppliedSearch("");
    setSelectedCategory("");
    setMinPriceDraft("");
    setMaxPriceDraft("");
    setPage(1);
    announce("Cleared catalogue filters.");
  }, [announce]);

  if (storeState.status === "loading") {
    return (
      <div className="space-y-6">
        <div className="rounded-2xl border border-stone-200 bg-white p-8 shadow-xs">
          <div className="h-6 w-48 animate-pulse rounded bg-stone-200" />
          <div className="mt-3 h-4 w-80 max-w-full animate-pulse rounded bg-stone-100" />
        </div>
        <LoadingCard label="Connecting to storefront catalogue..." />
      </div>
    );
  }

  if (storeState.status === "unavailable") {
    return (
      <section className="mx-auto max-w-xl rounded-2xl border border-stone-200 bg-white p-8 text-center shadow-xs">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-red-50 text-red-600">
          <StoreIcon className="h-6 w-6" />
        </div>
        <h1 className="mt-4 text-xl font-semibold tracking-tight text-slate-900">
          Storefront Currently Unavailable
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-slate-600">
          This demo storefront is not currently enabled or configured on the
          backend server. Check back shortly or try again.
        </p>
        <button
          type="button"
          onClick={retryStore}
          className="mt-6 inline-flex min-h-10 items-center gap-2 rounded-full bg-slate-900 px-5 py-2 text-sm font-semibold text-white transition-colors hover:bg-slate-800"
        >
          <RefreshIcon className="h-4 w-4" />
          Try Again
        </button>
      </section>
    );
  }

  if (storeState.status === "error") {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
          Storefront Catalogue
        </h1>
        <ErrorAlert message={storeState.message} onRetry={retryStore} />
      </div>
    );
  }

  const { store } = storeState;

  return (
    <div className="space-y-6">
      <section className="relative overflow-hidden rounded-2xl border border-stone-200 bg-gradient-to-br from-white via-stone-50 to-amber-50/40 px-6 py-7 shadow-xs sm:px-8">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
          <div className="max-w-2xl">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-red-50 px-3 py-1 text-xs font-semibold text-red-700 ring-1 ring-inset ring-red-600/15">
              Live Storefront · {store.default_currency}
            </span>
            <h1 className="mt-3 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
              {store.name}
            </h1>
            <p className="mt-1.5 text-sm leading-relaxed text-slate-600">
              Browse active products with real-time store stock availability.
              Add available items to your cart and adjust quantities anytime.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 text-xs text-slate-600">
            <button
              type="button"
              onClick={() => setRefreshTick((t) => t + 1)}
              className="inline-flex min-h-9 items-center gap-1.5 rounded-full border border-stone-300 bg-white px-3.5 py-1.5 font-medium text-slate-700 transition-colors hover:bg-stone-50"
            >
              <RefreshIcon className="h-3.5 w-3.5" />
              Refresh stock
            </button>
          </div>
        </div>
      </section>

      <section
        aria-label="Catalogue search and filters"
        className="rounded-2xl border border-stone-200 bg-white p-4 shadow-xs sm:p-5"
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            setPage(1);
            setAppliedSearch(searchDraft.trim());
          }}
          className="grid grid-cols-1 gap-3.5 md:grid-cols-12 md:items-end"
        >
          <div className="md:col-span-5">
            <label
              htmlFor={searchInputId}
              className="block text-xs font-semibold uppercase tracking-wide text-slate-600"
            >
              Search products
            </label>
            <div className="relative mt-1.5 flex gap-2">
              <div className="relative flex-1">
                <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input
                  id={searchInputId}
                  type="search"
                  value={searchDraft}
                  onChange={(event) => {
                    const nextValue = event.target.value;
                    setSearchDraft(nextValue);
                    if (!nextValue.trim() && appliedSearch) {
                      setPage(1);
                      setAppliedSearch("");
                    }
                  }}
                  placeholder="Search by product name..."
                  className="min-h-10 w-full rounded-xl border border-stone-300 bg-white pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-red-600"
                />
              </div>
              <button
                type="submit"
                className="inline-flex min-h-10 shrink-0 items-center justify-center rounded-xl bg-slate-900 px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-slate-800"
              >
                Search
              </button>
            </div>
          </div>

          <div className="md:col-span-3">
            <label
              htmlFor={categorySelectId}
              className="block text-xs font-semibold uppercase tracking-wide text-slate-600"
            >
              Category
            </label>
            <select
              id={categorySelectId}
              value={selectedCategory}
              onChange={(event) => {
                setSelectedCategory(event.target.value);
                setPage(1);
              }}
              className="mt-1.5 min-h-10 w-full rounded-xl border border-stone-300 bg-white px-3 text-sm text-slate-900 focus:border-red-600"
            >
              <option value="">All categories</option>
              {knownCategories.map((category) => (
                <option key={category} value={category}>
                  {category}
                </option>
              ))}
            </select>
          </div>

          <div className="grid grid-cols-2 gap-2.5 md:col-span-4">
            <div>
              <label
                htmlFor={minPriceInputId}
                className="block text-xs font-semibold uppercase tracking-wide text-slate-600"
              >
                Min price
              </label>
              <input
                id={minPriceInputId}
                type="number"
                min="0"
                step="0.01"
                inputMode="decimal"
                value={minPriceDraft}
                onChange={(event) => setMinPriceDraft(event.target.value)}
                placeholder="0"
                className="mt-1.5 min-h-10 w-full rounded-xl border border-stone-300 bg-white px-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-red-600"
              />
            </div>

            <div>
              <label
                htmlFor={maxPriceInputId}
                className="block text-xs font-semibold uppercase tracking-wide text-slate-600"
              >
                Max price
              </label>
              <input
                id={maxPriceInputId}
                type="number"
                min="0"
                step="0.01"
                inputMode="decimal"
                value={maxPriceDraft}
                onChange={(event) => setMaxPriceDraft(event.target.value)}
                placeholder="Any"
                className="mt-1.5 min-h-10 w-full rounded-xl border border-stone-300 bg-white px-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-red-600"
              />
            </div>
          </div>
        </form>

        {knownCategories.length > 0 || hasAnyFilter ? (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-stone-100 pt-3.5">
            {knownCategories.length > 0 ? (
              <div
                aria-label="Quick category filters"
                className="shop-pill-row items-center gap-1.5"
              >
                <button
                  type="button"
                  onClick={() => {
                    setSelectedCategory("");
                    setPage(1);
                  }}
                  aria-pressed={selectedCategory === ""}
                  className={`inline-flex min-h-8 items-center rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                    selectedCategory === ""
                      ? "bg-slate-900 text-white"
                      : "bg-stone-100 text-slate-700 hover:bg-stone-200"
                  }`}
                >
                  All
                </button>
                {knownCategories.map((category) => {
                  const active = selectedCategory === category;
                  return (
                    <button
                      key={category}
                      type="button"
                      onClick={() => {
                        setSelectedCategory(active ? "" : category);
                        setPage(1);
                      }}
                      aria-pressed={active}
                      className={`inline-flex min-h-8 items-center rounded-full px-3 py-1 text-xs font-medium transition-colors ${
                        active
                          ? "bg-slate-900 text-white"
                          : "bg-stone-100 text-slate-700 hover:bg-stone-200"
                      }`}
                    >
                      {category}
                    </button>
                  );
                })}
              </div>
            ) : (
              <span />
            )}

            {hasAnyFilter ? (
              <button
                type="button"
                onClick={handleClearFilters}
                className="inline-flex min-h-8 shrink-0 items-center rounded-full border border-stone-300 bg-white px-3.5 py-1 text-xs font-semibold text-slate-700 transition-colors hover:bg-stone-50"
              >
                Clear filters
              </button>
            ) : null}
          </div>
        ) : null}

        {invalidPriceRange ? (
          <p role="alert" className="mt-3 text-xs font-medium text-red-600">
            Minimum price cannot be greater than maximum price.
          </p>
        ) : null}
      </section>

      {error ? (
        <ErrorAlert
          message={error}
          onRetry={() => setRefreshTick((t) => t + 1)}
        />
      ) : null}

      {loading ? (
        <LoadingCard label="Loading products and live inventory..." />
      ) : !error && filteredProducts.length === 0 ? (
        <EmptyState
          title={
            hasAnyFilter
              ? "No products match your filters"
              : "No active products available yet"
          }
          description={
            hasAnyFilter
              ? totalPages > 1 && hasPriceFilter
                ? "No products on this page match your price range. Clear filters or browse another page."
                : "Try a different search term, category, or price range."
              : "This storefront does not have any active products listed right now."
          }
          action={
            hasAnyFilter ? (
              <button
                type="button"
                onClick={handleClearFilters}
                className="inline-flex min-h-10 items-center justify-center rounded-full bg-slate-900 px-5 py-2 text-sm font-semibold text-white transition-colors hover:bg-slate-800"
              >
                Clear filters
              </button>
            ) : undefined
          }
        />
      ) : !error ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
            <p className="tabular-nums">
              {hasPriceFilter ? (
                <>
                  Showing{" "}
                  <span className="font-semibold text-slate-900">
                    {filteredProducts.length}
                  </span>{" "}
                  of{" "}
                  <span className="font-semibold text-slate-900">
                    {products.length}
                  </span>{" "}
                  items on this page matching price range
                  {totalPages > 1 ? ` (${total} total active in store)` : ""}
                </>
              ) : (
                <>
                  Showing{" "}
                  <span className="font-semibold text-slate-900">
                    {filteredProducts.length}
                  </span>{" "}
                  of{" "}
                  <span className="font-semibold text-slate-900">{total}</span>{" "}
                  {total === 1 ? "product" : "products"}
                </>
              )}
            </p>
          </div>

          <ul
            role="list"
            className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4"
          >
            {filteredProducts.map((product) => {
              const lookup = inventoryByProductId[product.id];
              const inv =
                lookup && lookup.status === "tracked" ? lookup.item : null;
              const isUntracked = !lookup || lookup.status === "untracked";
              const isStockError = lookup?.status === "error";
              const availableQty = inv?.available_quantity ?? 0;
              const canAddToCart =
                Boolean(inv) && !isUntracked && !isStockError && availableQty > 0;
              const cartQty = getCartQuantity(product.id);
              const atStockLimit = canAddToCart && cartQty >= availableQty;
              const visual = getPlaceholderVisual(product.category, product.name);

              return (
                <li
                  key={product.id}
                  className="flex min-w-0 flex-col overflow-hidden rounded-2xl border border-stone-200 bg-white shadow-xs transition-shadow hover:shadow-md"
                >
                  <div
                    className={`relative flex aspect-[4/3] items-end justify-between overflow-hidden bg-gradient-to-br ${visual.surfaceClass} p-4`}
                  >
                    <svg
                      aria-hidden="true"
                      viewBox="0 0 160 120"
                      className="pointer-events-none absolute -right-4 -top-4 h-36 w-36 opacity-20"
                      fill="none"
                    >
                      <circle
                        cx="95"
                        cy="45"
                        r="44"
                        stroke={visual.accentStroke}
                        strokeWidth="1.5"
                      />
                      <circle
                        cx="95"
                        cy="45"
                        r="26"
                        stroke={visual.accentStroke}
                        strokeWidth="1.5"
                        strokeDasharray="4 4"
                      />
                    </svg>

                    <div className="relative flex w-full items-center justify-between gap-2">
                      {product.category ? (
                        <span
                          className={`inline-flex max-w-[70%] truncate rounded-full px-2.5 py-1 text-[11px] font-semibold ring-1 ring-inset ${visual.badgeClass}`}
                        >
                          {product.category}
                        </span>
                      ) : (
                        <span
                          className={`inline-flex rounded-full px-2.5 py-1 text-[11px] font-semibold ring-1 ring-inset ${visual.badgeClass}`}
                        >
                          Catalogue
                        </span>
                      )}

                      <span
                        aria-hidden="true"
                        className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-white/85 text-xs font-bold tracking-wider text-slate-700 shadow-xs ring-1 ring-slate-900/5"
                      >
                        {visual.monogram}
                      </span>
                    </div>
                  </div>

                  <div className="flex flex-1 flex-col justify-between gap-4 p-4">
                    <div className="min-w-0 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                        {inv ? (
                          <StockStatusBadge status={inv.stock_status} />
                        ) : isStockError ? (
                          <span className="inline-flex items-center rounded-full bg-amber-50 px-2.5 py-0.5 text-xs font-medium text-amber-800 ring-1 ring-inset ring-amber-600/20">
                            Stock check failed
                          </span>
                        ) : (
                          <span className="inline-flex items-center rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-600 ring-1 ring-inset ring-slate-500/20">
                            Stock untracked
                          </span>
                        )}

                        <span className="text-xs font-medium tabular-nums text-slate-500">
                          {inv
                            ? inv.available_quantity === 0
                              ? "0 left"
                              : `${inv.available_quantity} available`
                            : "Not purchasable"}
                        </span>
                      </div>

                      <h2 className="text-base font-semibold leading-snug text-slate-900">
                        {product.name}
                      </h2>

                      {product.description ? (
                        <p className="shop-line-clamp-2 text-xs leading-relaxed text-slate-600">
                          {product.description}
                        </p>
                      ) : null}
                    </div>

                    <div className="space-y-3 border-t border-stone-100 pt-3">
                      <div className="flex items-baseline justify-between gap-2">
                        <p className="text-lg font-bold tracking-tight tabular-nums text-slate-900">
                          {formatMoney(product.price, product.currency)}
                        </p>
                        <span className="font-mono text-[11px] font-medium uppercase text-slate-500">
                          {product.currency}
                        </span>
                      </div>

                      {cartQty > 0 ? (
                        <div className="flex items-center justify-between gap-2">
                          <div className="inline-flex flex-1 items-center justify-between rounded-full border border-slate-200 bg-stone-50 px-1 py-0.5">
                            <button
                              type="button"
                              onClick={() => {
                                setCartQuantity(
                                  product.id,
                                  cartQty - 1,
                                  availableQty > 0 ? availableQty : undefined
                                );
                                announce(
                                  cartQty <= 1
                                    ? `Removed ${product.name} from cart.`
                                    : `Updated ${product.name} quantity to ${cartQty - 1}.`
                                );
                              }}
                              aria-label={`Decrease ${product.name} quantity`}
                              className="inline-flex h-8 w-8 items-center justify-center rounded-full text-slate-700 transition-colors hover:bg-white"
                            >
                              <MinusIcon className="h-3.5 w-3.5" />
                            </button>
                            <span className="text-xs font-semibold tabular-nums text-slate-900">
                              {cartQty} in cart
                            </span>
                            <button
                              type="button"
                              disabled={!canAddToCart || atStockLimit}
                              onClick={() => {
                                const added = addToCart(product.id, availableQty, 1);
                                if (added) {
                                  announce(
                                    `Added another ${product.name} to cart (${cartQty + 1} in cart).`
                                  );
                                }
                              }}
                              aria-label={`Increase ${product.name} quantity`}
                              className="inline-flex h-8 w-8 items-center justify-center rounded-full text-slate-700 transition-colors hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
                            >
                              <PlusIcon className="h-3.5 w-3.5" />
                            </button>
                          </div>

                          <button
                            type="button"
                            onClick={openCart}
                            className="inline-flex min-h-9 shrink-0 items-center justify-center rounded-full border border-slate-900 px-3 py-1.5 text-xs font-semibold text-slate-900 transition-colors hover:bg-slate-900 hover:text-white"
                          >
                            View Cart
                          </button>
                        </div>
                      ) : (
                        <button
                          type="button"
                          disabled={!canAddToCart}
                          onClick={() => {
                            const added = addToCart(product.id, availableQty, 1);
                            if (added) {
                              announce(`Added ${product.name} to cart.`);
                            }
                          }}
                          className="inline-flex min-h-10 w-full items-center justify-center gap-2 rounded-full bg-slate-900 px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-slate-800 disabled:cursor-not-allowed disabled:bg-stone-200 disabled:text-stone-500"
                        >
                          <CartIcon className="h-4 w-4 shrink-0" />
                          <span>
                            {!inv
                              ? "Unavailable"
                              : availableQty <= 0
                                ? "Out of Stock"
                                : "Add to Cart"}
                          </span>
                        </button>
                      )}
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>

          {totalPages > 1 ? (
            <div className="overflow-hidden rounded-2xl border border-stone-200 bg-white">
              <PaginationBar
                page={page}
                totalPages={totalPages}
                total={total}
                pageSize={PAGE_SIZE}
                onPageChange={(nextPage) => setPage(nextPage)}
              />
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
