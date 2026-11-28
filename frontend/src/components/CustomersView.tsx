"use client";

import React, { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  ApiError,
  createCustomer,
  getCustomer,
  listCustomers,
  listOrders,
  updateCustomer,
} from "@/lib/api";
import { formatDateTime, formatMoney, shortUuid } from "@/lib/format";
import type {
  Customer,
  CustomerCreate,
  CustomerUpdate,
  Order,
} from "@/lib/types";
import { PlusIcon, SearchIcon } from "./Icons";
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
const PHONE_REGEX = /^\+?[0-9]{7,15}$/;
const EMAIL_REGEX = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

interface CustomerFormState {
  name: string;
  phone: string;
  email: string;
  whatsapp_id: string;
  instagram_id: string;
}

const EMPTY_FORM: CustomerFormState = {
  name: "",
  phone: "",
  email: "",
  whatsapp_id: "",
  instagram_id: "",
};

function cleanOptionalField(value: string): string | null {
  const trimmed = value.trim();
  return trimmed || null;
}

function validateCustomerForm(form: CustomerFormState): string | null {
  const name = cleanOptionalField(form.name);
  const rawPhone = cleanOptionalField(form.phone);
  const rawEmail = cleanOptionalField(form.email);
  const whatsappId = cleanOptionalField(form.whatsapp_id);
  const instagramId = cleanOptionalField(form.instagram_id);

  if (!name && !rawPhone && !rawEmail && !whatsappId && !instagramId) {
    return "Provide at least one of name, phone, email, WhatsApp ID, or Instagram ID.";
  }

  if (rawPhone) {
    const compact = rawPhone.replace(/[\s().-]+/g, "");
    if (!PHONE_REGEX.test(compact)) {
      return "Phone number must contain 7 to 15 digits with an optional leading '+'.";
    }
  }

  if (rawEmail) {
    const lowered = rawEmail.toLowerCase();
    if (lowered.length > 320 || !EMAIL_REGEX.test(lowered)) {
      return "Enter a valid email address.";
    }
  }

  return null;
}

export function CustomersView() {
  const { storeId, hydrated } = useStoreContext();

  const [customers, setCustomers] = useState<Customer[]>([]);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(0);
  const [page, setPage] = useState(1);

  const [searchDraft, setSearchDraft] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");

  const [resolvedKey, setResolvedKey] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);

  const queryKey = storeId
    ? `${storeId}:${appliedSearch}:${page}:${refreshTick}`
    : "";
  const loading = Boolean(hydrated && storeId && resolvedKey !== queryKey);

  // Add/Edit modal state
  const [formMode, setFormMode] = useState<"create" | "edit" | null>(null);
  const [editingCustomer, setEditingCustomer] = useState<Customer | null>(null);
  const [formState, setFormState] = useState<CustomerFormState>(EMPTY_FORM);
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Customer details modal
  const [selectedCustomer, setSelectedCustomer] = useState<Customer | null>(
    null
  );
  const [customerOrders, setCustomerOrders] = useState<Order[]>([]);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const detailRequestSeqRef = useRef(0);

  const searchInputId = useId();

  useEffect(() => {
    if (!hydrated || !storeId) return;
    const controller = new AbortController();
    const activeKey = `${storeId}:${appliedSearch}:${page}:${refreshTick}`;

    listCustomers(
      {
        storeId,
        search: appliedSearch || undefined,
        page,
        pageSize: PAGE_SIZE,
      },
      controller.signal
    )
      .then((res) => {
        if (controller.signal.aborted) return;
        setError(null);
        setCustomers(res.items);
        setTotal(res.total);
        setTotalPages(res.total_pages);
        setResolvedKey(activeKey);
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setError(
          err instanceof ApiError ? err.message : "Failed to load customers."
        );
        setResolvedKey(activeKey);
      });

    return () => {
      controller.abort();
    };
  }, [hydrated, storeId, appliedSearch, page, refreshTick]);

  const reloadCustomers = useCallback(() => {
    setRefreshTick((t) => t + 1);
  }, []);

  const openCreateModal = () => {
    setFormMode("create");
    setEditingCustomer(null);
    setFormState(EMPTY_FORM);
    setFormError(null);
  };

  const openEditModal = (customer: Customer) => {
    setFormMode("edit");
    setEditingCustomer(customer);
    setFormState({
      name: customer.name ?? "",
      phone: customer.phone ?? "",
      email: customer.email ?? "",
      whatsapp_id: customer.whatsapp_id ?? "",
      instagram_id: customer.instagram_id ?? "",
    });
    setFormError(null);
  };

  const closeCustomerDetails = useCallback(() => {
    detailRequestSeqRef.current += 1;
    setDetailLoading(false);
    setDetailError(null);
    setSelectedCustomer(null);
  }, []);

  const openCustomerDetails = async (customer: Customer) => {
    if (!storeId) return;
    const reqId = ++detailRequestSeqRef.current;
    setSelectedCustomer(customer);
    setCustomerOrders([]);
    setDetailError(null);
    setDetailLoading(true);
    try {
      const [freshCustomer, ordersRes] = await Promise.all([
        getCustomer(storeId, customer.id),
        listOrders({
          storeId,
          customerId: customer.id,
          page: 1,
          pageSize: 10,
        }),
      ]);
      if (detailRequestSeqRef.current !== reqId) return;
      setSelectedCustomer(freshCustomer);
      setCustomerOrders(ordersRes.items);
    } catch (err) {
      if (detailRequestSeqRef.current !== reqId) return;
      setDetailError(
        err instanceof ApiError
          ? err.message
          : "Failed to load customer details."
      );
    } finally {
      if (detailRequestSeqRef.current === reqId) {
        setDetailLoading(false);
      }
    }
  };

  const handleSaveCustomer = async (
    event: React.FormEvent<HTMLFormElement>
  ) => {
    event.preventDefault();
    if (!storeId) return;

    const validationError = validateCustomerForm(formState);
    if (validationError) {
      setFormError(validationError);
      return;
    }

    setSubmitting(true);
    setFormError(null);

    try {
      if (formMode === "create") {
        const payload: CustomerCreate = {
          store_id: storeId,
          name: cleanOptionalField(formState.name),
          phone: cleanOptionalField(formState.phone),
          email: cleanOptionalField(formState.email),
          whatsapp_id: cleanOptionalField(formState.whatsapp_id),
          instagram_id: cleanOptionalField(formState.instagram_id),
        };
        const created = await createCustomer(payload);
        setStatusMessage(
          `Created customer "${
            created.name || created.phone || created.email || shortUuid(created.id)
          }".`
        );
      } else if (formMode === "edit" && editingCustomer) {
        const payload: CustomerUpdate = {};
        const nextName = cleanOptionalField(formState.name);
        const nextPhone = cleanOptionalField(formState.phone);
        const nextEmail = cleanOptionalField(formState.email);
        const nextWa = cleanOptionalField(formState.whatsapp_id);
        const nextIg = cleanOptionalField(formState.instagram_id);

        if (nextName !== editingCustomer.name) payload.name = nextName;
        if (nextPhone !== editingCustomer.phone) payload.phone = nextPhone;
        if (nextEmail !== editingCustomer.email) payload.email = nextEmail;
        if (nextWa !== editingCustomer.whatsapp_id) payload.whatsapp_id = nextWa;
        if (nextIg !== editingCustomer.instagram_id) payload.instagram_id = nextIg;

        if (Object.keys(payload).length === 0) {
          setFormError("Change at least one field before saving.");
          setSubmitting(false);
          return;
        }

        const updated = await updateCustomer(storeId, editingCustomer.id, payload);
        if (selectedCustomer?.id === updated.id) {
          setSelectedCustomer(updated);
        }
        setStatusMessage(
          `Updated customer "${
            updated.name || updated.phone || updated.email || shortUuid(updated.id)
          }".`
        );
      }

      setFormMode(null);
      reloadCustomers();
    } catch (err) {
      setFormError(
        err instanceof ApiError ? err.message : "Failed to save customer."
      );
    } finally {
      setSubmitting(false);
    }
  };

  const handleSearchSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setPage(1);
    setAppliedSearch(searchDraft.trim());
  };

  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Customers"
        description="Search, create, and update store customers, contact identifiers, and order history."
        actions={
          storeId ? (
            <button
              type="button"
              onClick={openCreateModal}
              className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white shadow-xs transition-colors hover:bg-red-700"
            >
              <PlusIcon />
              Add Customer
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
        <StoreRequiredCard sectionName="Customers" />
      ) : (
        <>
          <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
            <search>
              <form
                onSubmit={handleSearchSubmit}
                className="flex flex-col gap-3 sm:flex-row sm:items-end"
              >
                <div className="flex-1">
                  <label
                    htmlFor={searchInputId}
                    className="block text-xs font-medium text-slate-600"
                  >
                    Search by customer name, phone, or email
                  </label>
                  <div className="relative mt-1">
                    <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                    <input
                      id={searchInputId}
                      name="search"
                      type="search"
                      value={searchDraft}
                      onChange={(e) => setSearchDraft(e.target.value)}
                      placeholder="e.g. Ananya, +9198..., or customer@example.com"
                      className="block min-h-10 w-full rounded-lg border border-slate-300 bg-white pl-9 pr-3 text-sm text-slate-900 placeholder:text-slate-400 focus:border-red-600"
                    />
                  </div>
                </div>
                <div className="flex gap-2">
                  <button
                    type="submit"
                    className="min-h-10 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
                  >
                    Search
                  </button>
                  {appliedSearch ? (
                    <button
                      type="button"
                      onClick={() => {
                        setSearchDraft("");
                        setAppliedSearch("");
                        setPage(1);
                      }}
                      className="min-h-10 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      Reset
                    </button>
                  ) : null}
                </div>
              </form>
            </search>
          </section>

          {error ? (
            <ErrorAlert message={error} onRetry={reloadCustomers} />
          ) : loading ? (
            <LoadingCard label="Loading store customers..." />
          ) : customers.length === 0 ? (
            <EmptyState
              title="No matching customers"
              description={
                appliedSearch
                  ? "No customer profiles match your search query."
                  : "This store has no customer profiles recorded yet. Add a customer profile to get started."
              }
              action={
                !appliedSearch ? (
                  <button
                    type="button"
                    onClick={openCreateModal}
                    className="inline-flex min-h-10 items-center gap-2 rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700"
                  >
                    <PlusIcon />
                    Add Customer
                  </button>
                ) : undefined
              }
            />
          ) : (
            <section className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs">
              <div
                tabIndex={0}
                role="region"
                aria-labelledby="customers-table-caption"
                className="table-wrapper"
              >
                <table className="data-table responsive-stack-table text-left text-sm">
                  <caption
                    id="customers-table-caption"
                    className="visually-hidden"
                  >
                    Store customers directory
                  </caption>
                  <thead>
                    <tr className="border-b border-slate-200 text-xs font-semibold uppercase tracking-wider text-slate-500">
                      <th scope="col" className="px-5 py-3.5">
                        Customer
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        Phone
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        Email
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        Channel IDs
                      </th>
                      <th scope="col" className="px-4 py-3.5">
                        Joined
                      </th>
                      <th scope="col" className="px-5 py-3.5 text-right">
                        Actions
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {customers.map((customer) => (
                      <tr key={customer.id} className="hover:bg-slate-50/70">
                        <th
                          scope="row"
                          className="px-5 py-3.5 font-medium text-slate-900"
                        >
                          <div>
                            <p className="font-semibold text-slate-900">
                              {customer.name || "Unnamed Customer"}
                            </p>
                            <p className="mt-0.5 font-mono text-[11px] font-normal text-slate-500">
                              {shortUuid(customer.id)}
                            </p>
                          </div>
                        </th>
                        <td
                          data-label="Phone"
                          className="px-4 py-3.5 font-mono text-xs text-slate-700"
                        >
                          {customer.phone || "—"}
                        </td>
                        <td
                          data-label="Email"
                          className="px-4 py-3.5 text-slate-700"
                        >
                          {customer.email || "—"}
                        </td>
                        <td data-label="Channel IDs" className="px-4 py-3.5">
                          <div className="flex flex-wrap gap-1.5">
                            {customer.whatsapp_id ? (
                              <span className="inline-flex items-center rounded-md bg-emerald-50 px-2 py-0.5 font-mono text-[11px] font-medium text-emerald-700 ring-1 ring-inset ring-emerald-600/20">
                                WA: {customer.whatsapp_id}
                              </span>
                            ) : null}
                            {customer.instagram_id ? (
                              <span className="inline-flex items-center rounded-md bg-rose-50 px-2 py-0.5 font-mono text-[11px] font-medium text-rose-700 ring-1 ring-inset ring-rose-600/20">
                                IG: {customer.instagram_id}
                              </span>
                            ) : null}
                            {!customer.whatsapp_id && !customer.instagram_id ? (
                              <span className="text-xs text-slate-400">—</span>
                            ) : null}
                          </div>
                        </td>
                        <td
                          data-label="Joined"
                          className="px-4 py-3.5 text-xs text-slate-500"
                        >
                          {formatDateTime(customer.created_at)}
                        </td>
                        <td
                          data-actions="true"
                          className="px-5 py-3.5 text-right"
                        >
                          <div className="inline-flex flex-wrap justify-end gap-1.5">
                            <button
                              type="button"
                              onClick={() => void openCustomerDetails(customer)}
                              aria-label={`View profile for ${
                                customer.name || customer.phone || customer.id
                              }`}
                              className="min-h-8 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                            >
                              Details
                            </button>
                            <button
                              type="button"
                              onClick={() => openEditModal(customer)}
                              aria-label={`Edit profile for ${
                                customer.name || customer.phone || customer.id
                              }`}
                              className="min-h-8 rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
                            >
                              Edit
                            </button>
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

      {/* Add / Edit Customer Dialog */}
      <ModalDialog
        open={formMode !== null}
        onClose={() => !submitting && setFormMode(null)}
        title={formMode === "create" ? "Add Customer" : "Edit Customer"}
        subtitle={
          formMode === "create"
            ? "Create a store-scoped customer profile (phone and email normalized automatically)."
            : editingCustomer
              ? `Editing customer ${shortUuid(editingCustomer.id)}`
              : undefined
        }
      >
        <form onSubmit={handleSaveCustomer} className="space-y-4" noValidate>
          {formError ? <ErrorAlert message={formError} /> : null}

          <p className="text-xs text-slate-600">
            Provide at least one identifier (name, phone, email, WhatsApp ID, or
            Instagram ID). Duplicate contact or channel identifiers within the
            same store are rejected.
          </p>

          <div>
            <label
              htmlFor="customer-name"
              className="block text-sm font-medium text-slate-800"
            >
              Full Name
            </label>
            <input
              id="customer-name"
              name="name"
              type="text"
              autoFocus
              maxLength={255}
              autoComplete="name"
              value={formState.name}
              onChange={(e) => {
                setFormState((prev) => ({ ...prev, name: e.target.value }));
                if (formError) setFormError(null);
              }}
              placeholder="e.g. Aarav Mehta"
              className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 focus:border-red-600"
            />
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="customer-phone"
                className="block text-sm font-medium text-slate-800"
              >
                Phone Number
              </label>
              <input
                id="customer-phone"
                name="phone"
                type="tel"
                maxLength={32}
                autoComplete="tel"
                value={formState.phone}
                onChange={(e) => {
                  setFormState((prev) => ({ ...prev, phone: e.target.value }));
                  if (formError) setFormError(null);
                }}
                placeholder="+91 98765-43210"
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 font-mono text-sm text-slate-900 focus:border-red-600"
              />
            </div>

            <div>
              <label
                htmlFor="customer-email"
                className="block text-sm font-medium text-slate-800"
              >
                Email Address
              </label>
              <input
                id="customer-email"
                name="email"
                type="email"
                maxLength={320}
                autoComplete="email"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={formState.email}
                onChange={(e) => {
                  setFormState((prev) => ({ ...prev, email: e.target.value }));
                  if (formError) setFormError(null);
                }}
                placeholder="customer@example.com"
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 text-sm text-slate-900 focus:border-red-600"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <div>
              <label
                htmlFor="customer-wa"
                className="block text-sm font-medium text-slate-800"
              >
                WhatsApp ID
              </label>
              <input
                id="customer-wa"
                name="whatsapp_id"
                type="text"
                maxLength={128}
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={formState.whatsapp_id}
                onChange={(e) => {
                  setFormState((prev) => ({
                    ...prev,
                    whatsapp_id: e.target.value,
                  }));
                  if (formError) setFormError(null);
                }}
                placeholder="919876543210"
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 font-mono text-sm text-slate-900 focus:border-red-600"
              />
            </div>

            <div>
              <label
                htmlFor="customer-ig"
                className="block text-sm font-medium text-slate-800"
              >
                Instagram ID
              </label>
              <input
                id="customer-ig"
                name="instagram_id"
                type="text"
                maxLength={128}
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={formState.instagram_id}
                onChange={(e) => {
                  setFormState((prev) => ({
                    ...prev,
                    instagram_id: e.target.value,
                  }));
                  if (formError) setFormError(null);
                }}
                placeholder="ig_handle_123"
                className="mt-1.5 block min-h-11 w-full rounded-lg border border-slate-300 px-3.5 py-2 font-mono text-sm text-slate-900 focus:border-red-600"
              />
            </div>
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
                  ? "Create Customer"
                  : "Save Changes"}
            </button>
          </div>
        </form>
      </ModalDialog>

      {/* Customer Details Dialog */}
      <ModalDialog
        open={selectedCustomer !== null}
        onClose={closeCustomerDetails}
        title={selectedCustomer?.name || "Customer Profile"}
        subtitle={
          selectedCustomer
            ? `Customer ID: ${selectedCustomer.id}${
                detailLoading ? " · Syncing..." : ""
              }`
            : undefined
        }
        wide
        closeOnBackdrop
      >
        {selectedCustomer ? (
          <div className="space-y-5">
            {detailError ? <ErrorAlert message={detailError} /> : null}

            <div className="flex justify-end">
              <button
                type="button"
                onClick={() => openEditModal(selectedCustomer)}
                className="min-h-9 rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Edit Profile
              </button>
            </div>

            <dl className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <dt className="text-xs font-medium text-slate-500">Phone</dt>
                <dd className="mt-1 font-mono text-sm text-slate-900">
                  {selectedCustomer.phone || "—"}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <dt className="text-xs font-medium text-slate-500">Email</dt>
                <dd className="mt-1 text-sm text-slate-900">
                  {selectedCustomer.email || "—"}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <dt className="text-xs font-medium text-slate-500">
                  WhatsApp ID
                </dt>
                <dd className="mt-1 font-mono text-sm text-slate-900">
                  {selectedCustomer.whatsapp_id || "—"}
                </dd>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                <dt className="text-xs font-medium text-slate-500">
                  Instagram ID
                </dt>
                <dd className="mt-1 font-mono text-sm text-slate-900">
                  {selectedCustomer.instagram_id || "—"}
                </dd>
              </div>
            </dl>

            {Object.keys(selectedCustomer.metadata_json || {}).length > 0 ? (
              <div>
                <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Metadata
                </h2>
                <pre className="mt-1.5 overflow-x-auto rounded-lg border border-slate-200 bg-slate-50 p-3 font-mono text-xs text-slate-800">
                  {JSON.stringify(selectedCustomer.metadata_json, null, 2)}
                </pre>
              </div>
            ) : null}

            <div>
              <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Recent Orders
              </h2>
              {detailLoading ? (
                <p className="mt-2 text-xs text-slate-500">
                  Loading order history...
                </p>
              ) : customerOrders.length === 0 ? (
                <p className="mt-2 text-xs text-slate-500">
                  No orders recorded for this customer yet.
                </p>
              ) : (
                <div className="mt-2 overflow-x-auto rounded-lg border border-slate-200">
                  <table className="w-full border-collapse text-left text-xs">
                    <thead className="bg-slate-50 font-semibold uppercase tracking-wider text-slate-500">
                      <tr>
                        <th scope="col" className="px-3.5 py-2.5">
                          Order #
                        </th>
                        <th scope="col" className="px-3.5 py-2.5">
                          Status
                        </th>
                        <th scope="col" className="px-3.5 py-2.5 text-right">
                          Total
                        </th>
                        <th scope="col" className="px-3.5 py-2.5 text-right">
                          Placed
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {customerOrders.map((ord) => (
                        <tr key={ord.id}>
                          <td className="px-3.5 py-2.5 font-mono font-semibold text-slate-900">
                            {ord.order_number}
                          </td>
                          <td className="px-3.5 py-2.5">
                            <OrderStatusBadge status={ord.status} />
                          </td>
                          <td className="px-3.5 py-2.5 text-right font-semibold tabular-nums text-slate-900">
                            {formatMoney(ord.total_amount, ord.currency)}
                          </td>
                          <td className="px-3.5 py-2.5 text-right text-slate-500">
                            {formatDateTime(ord.placed_at)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            <p className="border-t border-slate-200 pt-3 text-xs text-slate-500">
              Created {formatDateTime(selectedCustomer.created_at)} · Updated{" "}
              {formatDateTime(selectedCustomer.updated_at)}. Customer deletion
              is disabled by backend integrity policy.
            </p>
          </div>
        ) : null}
      </ModalDialog>
    </div>
  );
}
