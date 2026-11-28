"use client";

import React, { useCallback, useEffect, useId, useMemo, useState } from "react";
import {
  ApiError,
  createProduct,
  deactivateProduct,
  getInventoryByProduct,
  getProduct,
  listProducts,
  updateProduct,
} from "@/lib/api";
import { formatDateTime, formatMoney } from "@/lib/format";
import type { InventoryItem, Product } from "@/lib/types";
import { PlusIcon, SearchIcon } from "./Icons";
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

interface ProductFormState {
  name: string;
  sku: string;
  category: string;
  price: string;
  currency: string;
  description: string;
  is_active: boolean;
}

const EMPTY_FORM: ProductFormState = {
  name: "",
  sku: "",
  category: "",
  price: "0.00",
  currency: "INR",
  description: "",
  is_active: true,
};

export function ProductsView() {
  const { storeId, hydrated } = useStoreContext();

  const [items, setItems] = useState<Product[]>([]);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(0);
  const [page, setPage] = useState(1);

  const [searchDraft, setSearchDraft] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [activeFilter, setActiveFilter] = useState<"all" | "active" | "inactive">(
    "all"
  );

  const [resolvedKey, setResolvedKey] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const queryKey = storeId
    ? `${storeId}:${appliedSearch}:${categoryFilter}:${activeFilter}:${page}:${refreshTick}`
    : "";
  const loading = Boolean(hydrated && storeId && resolvedKey !== queryKey);

  // Add/Edit modal state
  const [formMode, setFormMode] = useState<"create" | "edit" | null>(null);
  const [editingProduct, setEditingProduct] = useState<Product | null>(null);
  const [formState, setFormState] = useState<ProductFormState>(EMPTY_FORM);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Details modal state
  const [detailProduct, setDetailProduct] = useState<Product | null>(null);
  const [detailInventory, setDetailInventory] = useState<InventoryItem | null>(
    null
  );
  const [detailLoading, setDetailLoading] = useState(false);

  // Deactivate modal state
  const [confirmDeactivate, setConfirmDeactivate] = useState<Product | null>(
    null
  );
  const [deactivating, setDeactivating] = useState(false);

  const searchInputId = useId();
  const categorySelectId = useId();
  const activeSelectId = useId();

  useEffect(() => {
    if (!hydrated || !storeId) return;
    const controller = new AbortController();
    const activeKey = `${storeId}:${appliedSearch}:${categoryFilter}:${activeFilter}:${page}:${refreshTick}`;

    listProducts(
      {
        storeId,
        search: appliedSearch || undefined,
        category: categoryFilter || undefined,
        isActive:
          activeFilter === "all" ? undefined : activeFilter === "active",
        page,
        pageSize: PAGE_SIZE,
      },
      controller.signal
    )
      .then((res) => {
        if (controller.signal.aborted) return;
        setError(null);
        setItems(res.items);
        setTotal(res.total);
        setTotalPages(res.total_pages);
        setResolvedKey(activeKey);
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiError ? err.message : "Failed to load products."
        );
        setResolvedKey(activeKey);
      });

    return () => {
      controller.abort();
    };
  }, [hydrated, storeId, appliedSearch, categoryFilter, activeFilter, page, refreshTick]);

  const reloadProducts = useCallback(() => {
    setRefreshTick((t) => t + 1);
  }, []);

  const categories = useMemo(() => {
    const set = new Set<string>();
    for (const p of items) {
      if (p.category?.trim()) set.add(p.category.trim());
    }
    if (categoryFilter.trim()) set.add(categoryFilter.trim());
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [items, categoryFilter]);

  const openCreateModal = () => {
    setFormMode("create");
    setEditingProduct(null);
    setFormState(EMPTY_FORM);
    setFormError(null);
  };

  const openEditModal = (product: Product) => {
    setFormMode("edit");
    setEditingProduct(product);
    setFormState({
      name: product.name,
      sku: product.sku,
      category: product.category ?? "",
      price: String(product.price),
      currency: product.currency,
      description: product.description ?? "",
      is_active: product.is_active,
    });
    setFormError(null);
  };

  const openDetailModal = async (product: Product) => {
    if (!storeId) return;
    setDetailProduct(product);
    setDetailInventory(null);
    setDetailLoading(true);
    try {
      const [freshProduct, inv] = await Promise.all([
        getProduct(storeId, product.id),
        getInventoryByProduct(storeId, product.id).catch(() => null),
      ]);
      setDetailProduct(freshProduct);
      setDetailInventory(inv);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Unable to load product details."
      );
    } finally {
      setDetailLoading(false);
    }
  };

  const handleSearchSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setPage(1);
    setAppliedSearch(searchDraft.trim());
  };

  const handleSaveProduct = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!storeId) return;

    const cleanName = formState.name.trim();
    const cleanSku = formState.sku.trim();
    const cleanCurrency = formState.currency.trim().toUpperCase();
    const parsedPrice = Number.parseFloat(formState.price);

    if (!cleanName) {
      setFormError("Product name is required.");
      return;
    }
    if (!cleanSku) {
      setFormError("SKU is required.");
      return;
    }
    if (!Number.isFinite(parsedPrice) || parsedPrice < 0) {
      setFormError("Price must be a non-negative number.");
      return;
    }
    if (!/^[A-Z]{3}$/.test(cleanCurrency)) {
      setFormError("Currency must be a 3-letter ISO code (e.g. INR, USD).");
      return;
    }

    setSubmitting(true);
    setFormError(null);

    try {
      const normalizedPrice = parsedPrice.toFixed(2);
      const cleanCategory = formState.category.trim() || null;
      const cleanDescription = formState.description.trim() || null;

      if (formMode === "create") {
        const created = await createProduct({
          store_id: storeId,
          name: cleanName,
          sku: cleanSku,
          category: cleanCategory,
          description: cleanDescription,
          price: normalizedPrice,
          currency: cleanCurrency,
          is_active: formState.is_active,
        });
        setStatusMessage(`Created product "${created.name}" (${created.sku}).`);
      } else if (formMode === "edit" && editingProduct) {
        const updated = await updateProduct(storeId, editingProduct.id, {
          name: cleanName,
          sku: cleanSku,
          category: cleanCategory,
          description: cleanDescription,
          price: normalizedPrice,
          currency: cleanCurrency,
          is_active: formState.is_active,
        });
        setStatusMessage(`Updated product "${updated.name}".`);
      }
      setFormMode(null);
      reloadProducts();
    } catch (err) {
      setFormError(
        err instanceof ApiError ? err.message : "Failed to save product."
      );
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeactivateConfirm = async () => {
    if (!storeId || !confirmDeactivate) return;
    setDeactivating(true);
    try {
      const deactivated = await deactivateProduct(
        storeId,
        confirmDeactivate.id
      );
      setStatusMessage(
        `Product "${deactivated.name}" deactivated (historical record preserved).`
      );
      setConfirmDeactivate(null);
      reloadProducts();
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Failed to deactivate product."
      );
    } finally {
      setDeactivating(false);
    }
  };

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Products"
        description="Manage your store catalog, SKUs, pricing, categories, and active status."
        actions={
          storeId ? (
            <button
              type="button"
              onClick={openCreateModal}
              className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white shadow-xs transition-colors hover:bg-red-700"
            >
              <PlusIcon />
              Add Product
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
            className="text-xs font-medium text-emerald-700 underline hover:text-emerald-900"
          >
            Dismiss
          </button>
        </div>
      ) : null}

      {!hydrated ? (
        <LoadingCard label="Restoring store session..." />
      ) : !storeId ? (
        <StoreRequiredCard sectionName="Products" />
      ) : (
        <>
          <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
            <search>
              <form
                onSubmit={handleSearchSubmit}
                className="grid grid-cols-1 gap-3 md:grid-cols-12 md:items-end"
              >
                <div className="md:col-span-5">
                  <label
                    htmlFor={searchInputId}
                    className="block text-xs font-medium text-slate-600"
                  >
                    Search by product name
                  </label>
                  <div className="relative mt-1">
                    <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                    <input
                      id={searchInputId}
                      name="search"
                      type="search"
                      value={searchDraft}
                      onChange={(e) => setSearchDraft(e.target.value)}
                      placeholder="e.g. Cotton Kurta"
                      className="block min-h-10 w-full rounded-lg border border-slate-300 bg-white pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-red-600"
                    />
                  </div>
                </div>

                <div className="md:col-span-3">
                  <label
                    htmlFor={categorySelectId}
                    className="block text-xs font-medium text-slate-600"
                  >
                    Category
                  </label>
                  <select
                    id={categorySelectId}
                    name="category"
                    value={categoryFilter}
                    onChange={(e) => {
                      setPage(1);
                      setCategoryFilter(e.target.value);
                    }}
                    className="mt-1 block min-h-10 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900 focus:border-red-600"
                  >
                    <option value="">All categories</option>
                    {categories.map((cat) => (
                      <option key={cat} value={cat}>
                        {cat}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="md:col-span-2">
                  <label
                    htmlFor={activeSelectId}
                    className="block text-xs font-medium text-slate-600"
                  >
                    Status
                  </label>
                  <select
                    id={activeSelectId}
                    name="is_active"
                    value={activeFilter}
                    onChange={(e) => {
                      setPage(1);
                      setActiveFilter(
                        e.target.value as "all" | "active" | "inactive"
                      );
                    }}
                    className="mt-1 block min-h-10 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm text-slate-900 focus:border-red-600"
                  >
                    <option value="all">All statuses</option>
                    <option value="active">Active</option>
                    <option value="inactive">Inactive</option>
                  </select>
                </div>

                <div className="flex gap-2 md:col-span-2">
                  <button
                    type="submit"
                    className="min-h-10 flex-1 rounded-lg bg-slate-900 px-3.5 py-2 text-sm font-medium text-white hover:bg-slate-800"
                  >
                    Filter
                  </button>
                  {appliedSearch || categoryFilter || activeFilter !== "all" ? (
                    <button
                      type="button"
                      onClick={() => {
                        setSearchDraft("");
                        setAppliedSearch("");
                        setCategoryFilter("");
                        setActiveFilter("all");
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
            <ErrorAlert message={error} onRetry={reloadProducts} />
          ) : loading ? (
            <LoadingCard label="Loading store products..." />
          ) : items.length === 0 ? (
            <EmptyState
              title="No matching products"
              description={
                appliedSearch || categoryFilter || activeFilter !== "all"
                  ? "No products match your current search or filter criteria."
                  : "This store has no products yet. Add your first product to start tracking stock and orders."
              }
              action={
                <button
                  type="button"
                  onClick={openCreateModal}
                  className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700"
                >
                  <PlusIcon />
                  Add Product
                </button>
              }
            />
          ) : (
            <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
              <div
                tabIndex={0}
                role="region"
                aria-labelledby="products-table-caption"
                className="table-wrapper"
              >
                <table className="data-table responsive-stack-table text-left text-sm">
                  <caption
                    id="products-table-caption"
                    className="visually-hidden"
                  >
                    Store product catalog
                  </caption>
                  <thead>
                    <tr className="border-b border-slate-200 text-xs font-semibold uppercase tracking-wider text-slate-500">
                      <th scope="col" className="px-5 py-3.5">
                        Product
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        SKU
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        Category
                      </th>
                      <th scope="col" className="px-4 py-3.5 text-right">
                        Price
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        Status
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
                    {items.map((product) => (
                      <tr key={product.id} className="hover:bg-slate-50/70">
                        <th
                          scope="row"
                          className="px-5 py-3.5 font-medium text-slate-900"
                        >
                          <div>
                            <p className="font-semibold text-slate-900">
                              {product.name}
                            </p>
                            {product.description ? (
                              <p className="mt-0.5 max-w-xs truncate text-xs font-normal text-slate-500">
                                {product.description}
                              </p>
                            ) : null}
                          </div>
                        </th>
                        <td
                          data-label="SKU"
                          className="px-4 py-3.5 font-mono text-xs text-slate-700"
                        >
                          {product.sku}
                        </td>
                        <td
                          data-label="Category"
                          className="px-4 py-3.5 text-slate-600"
                        >
                          {product.category || "—"}
                        </td>
                        <td
                          data-label="Price"
                          className="px-4 py-3.5 text-right font-medium tabular-nums text-slate-900"
                        >
                          {formatMoney(product.price, product.currency)}
                        </td>
                        <td data-label="Status" className="px-4 py-3.5">
                          <span
                            className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${
                              product.is_active
                                ? "bg-emerald-50 text-emerald-700 ring-emerald-600/20"
                                : "bg-slate-100 text-slate-600 ring-slate-500/20"
                            }`}
                          >
                            {product.is_active ? "Active" : "Inactive"}
                          </span>
                        </td>
                        <td
                          data-label="Updated"
                          className="px-4 py-3.5 text-xs text-slate-500"
                        >
                          {formatDateTime(product.updated_at)}
                        </td>
                        <td
                          data-actions="true"
                          className="px-5 py-3.5 text-right"
                        >
                          <div className="inline-flex flex-wrap justify-end gap-1.5">
                            <button
                              type="button"
                              onClick={() => void openDetailModal(product)}
                              aria-label={`View details for ${product.name}`}
                              className="min-h-8 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                            >
                              View
                            </button>
                            <button
                              type="button"
                              onClick={() => openEditModal(product)}
                              aria-label={`Edit ${product.name}`}
                              className="min-h-8 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                            >
                              Edit
                            </button>
                            {product.is_active ? (
                              <button
                                type="button"
                                onClick={() => setConfirmDeactivate(product)}
                                aria-label={`Deactivate ${product.name}`}
                                className="min-h-8 rounded-md border border-red-200 bg-red-50 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-100"
                              >
                                Deactivate
                              </button>
                            ) : null}
                          </div>
                        </td>
                      </tr>
                    ))}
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

      {/* Add / Edit Product Dialog */}
      <ModalDialog
        open={formMode !== null}
        onClose={() => !submitting && setFormMode(null)}
        title={formMode === "create" ? "Add Product" : "Edit Product"}
        subtitle={
          formMode === "create"
            ? "Create a store-scoped product in PostgreSQL."
            : editingProduct
              ? `Editing SKU ${editingProduct.sku}`
              : undefined
        }
      >
        <form onSubmit={handleSaveProduct} className="space-y-4" noValidate>
          {formError ? <ErrorAlert message={formError} /> : null}

          <div>
            <label
              htmlFor="product-name"
              className="block text-sm font-medium text-slate-800"
            >
              Product Name{" "}
              <span aria-hidden="true" className="text-red-600">
                *
              </span>
            </label>
            <input
              id="product-name"
              name="name"
              type="text"
              required
              autoFocus
              maxLength={255}
              value={formState.name}
              onChange={(e) =>
                setFormState((prev) => ({ ...prev, name: e.target.value }))
              }
              className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 focus:border-red-600"
            />
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="product-sku"
                className="block text-sm font-medium text-slate-800"
              >
                SKU{" "}
                <span aria-hidden="true" className="text-red-600">
                  *
                </span>
              </label>
              <input
                id="product-sku"
                name="sku"
                type="text"
                required
                maxLength={100}
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={formState.sku}
                onChange={(e) =>
                  setFormState((prev) => ({ ...prev, sku: e.target.value }))
                }
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 font-mono text-sm text-slate-900 focus:border-red-600"
              />
            </div>

            <div>
              <label
                htmlFor="product-category"
                className="block text-sm font-medium text-slate-800"
              >
                Category
              </label>
              <input
                id="product-category"
                name="category"
                type="text"
                maxLength={120}
                value={formState.category}
                onChange={(e) =>
                  setFormState((prev) => ({ ...prev, category: e.target.value }))
                }
                placeholder="e.g. Apparel"
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 focus:border-red-600"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="product-price"
                className="block text-sm font-medium text-slate-800"
              >
                Price{" "}
                <span aria-hidden="true" className="text-red-600">
                  *
                </span>
              </label>
              <input
                id="product-price"
                name="price"
                type="number"
                step="0.01"
                min="0"
                required
                value={formState.price}
                onChange={(e) =>
                  setFormState((prev) => ({ ...prev, price: e.target.value }))
                }
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm tabular-nums text-slate-900 focus:border-red-600"
              />
            </div>

            <div>
              <label
                htmlFor="product-currency"
                className="block text-sm font-medium text-slate-800"
              >
                Currency (ISO 4217){" "}
                <span aria-hidden="true" className="text-red-600">
                  *
                </span>
              </label>
              <input
                id="product-currency"
                name="currency"
                type="text"
                required
                maxLength={3}
                minLength={3}
                autoCorrect="off"
                spellCheck={false}
                value={formState.currency}
                onChange={(e) =>
                  setFormState((prev) => ({
                    ...prev,
                    currency: e.target.value.toUpperCase(),
                  }))
                }
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 font-mono text-sm uppercase text-slate-900 focus:border-red-600"
              />
            </div>
          </div>

          <div>
            <label
              htmlFor="product-description"
              className="block text-sm font-medium text-slate-800"
            >
              Description
            </label>
            <textarea
              id="product-description"
              name="description"
              rows={3}
              maxLength={5000}
              value={formState.description}
              onChange={(e) =>
                setFormState((prev) => ({
                  ...prev,
                  description: e.target.value,
                }))
              }
              className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 focus:border-red-600"
            />
          </div>

          <div className="flex items-center gap-2.5 pt-1">
            <input
              id="product-active"
              name="is_active"
              type="checkbox"
              checked={formState.is_active}
              onChange={(e) =>
                setFormState((prev) => ({
                  ...prev,
                  is_active: e.target.checked,
                }))
              }
              className="h-4 w-4 rounded border-slate-300"
            />
            <label
              htmlFor="product-active"
              className="text-sm font-medium text-slate-800"
            >
              Active in storefront catalog
            </label>
          </div>

          <div className="flex justify-end gap-2.5 border-t border-slate-200 pt-4">
            <button
              type="button"
              disabled={submitting}
              onClick={() => setFormMode(null)}
              className="min-h-10 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="min-h-10 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-60"
            >
              {submitting
                ? "Saving..."
                : formMode === "create"
                  ? "Create Product"
                  : "Save Changes"}
            </button>
          </div>
        </form>
      </ModalDialog>

      {/* Product Details Dialog */}
      <ModalDialog
        open={detailProduct !== null}
        onClose={() => setDetailProduct(null)}
        title={detailProduct?.name || "Product Details"}
        subtitle={detailProduct ? `SKU: ${detailProduct.sku}` : undefined}
        closeOnBackdrop
      >
        {detailProduct ? (
          <div className="space-y-5">
            <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <dt className="text-xs font-medium text-slate-500">Price</dt>
                <dd className="mt-1 text-base font-semibold tabular-nums text-slate-900">
                  {formatMoney(detailProduct.price, detailProduct.currency)}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <dt className="text-xs font-medium text-slate-500">Status</dt>
                <dd className="mt-1 text-sm font-semibold text-slate-900">
                  {detailProduct.is_active ? "Active" : "Inactive (Soft-deleted)"}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <dt className="text-xs font-medium text-slate-500">Category</dt>
                <dd className="mt-1 text-sm text-slate-800">
                  {detailProduct.category || "Uncategorized"}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <dt className="text-xs font-medium text-slate-500">
                  Inventory Record
                </dt>
                <dd className="mt-1">
                  {detailLoading ? (
                    <span className="text-xs text-slate-500">Loading...</span>
                  ) : detailInventory ? (
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold tabular-nums text-slate-900">
                        {detailInventory.available_quantity} units
                      </span>
                      <StockStatusBadge status={detailInventory.stock_status} />
                    </div>
                  ) : (
                    <span className="text-xs text-slate-500">
                      Not initialized yet
                    </span>
                  )}
                </dd>
              </div>
            </dl>

            <div>
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Description
              </h2>
              <p className="mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-slate-700">
                {detailProduct.description || "No description provided."}
              </p>
            </div>

            <div className="grid grid-cols-1 gap-2 border-t border-slate-200 pt-4 text-xs text-slate-500 sm:grid-cols-2">
              <p>
                ID:{" "}
                <span className="font-mono text-slate-700">
                  {detailProduct.id}
                </span>
              </p>
              <p>Updated: {formatDateTime(detailProduct.updated_at)}</p>
            </div>
          </div>
        ) : null}
      </ModalDialog>

      {/* Deactivate Confirmation Dialog */}
      <ModalDialog
        open={confirmDeactivate !== null}
        onClose={() => !deactivating && setConfirmDeactivate(null)}
        title="Deactivate Product"
        subtitle="Soft-delete keeps historical order references intact."
      >
        {confirmDeactivate ? (
          <div className="space-y-4">
            <p className="text-sm leading-relaxed text-slate-700">
              Are you sure you want to deactivate{" "}
              <span className="font-semibold text-slate-900">
                {confirmDeactivate.name}
              </span>{" "}
              (<span className="font-mono text-xs">{confirmDeactivate.sku}</span>)?
              Inactive products cannot be added to new orders, and you can
              reactivate them anytime via Edit.
            </p>
            <div className="flex justify-end gap-2.5 border-t border-slate-200 pt-4">
              <button
                type="button"
                autoFocus
                disabled={deactivating}
                onClick={() => setConfirmDeactivate(null)}
                className="min-h-10 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deactivating}
                onClick={() => void handleDeactivateConfirm()}
                className="min-h-10 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-60"
              >
                {deactivating ? "Deactivating..." : "Deactivate Product"}
              </button>
            </div>
          </div>
        ) : null}
      </ModalDialog>
    </div>
  );
}
