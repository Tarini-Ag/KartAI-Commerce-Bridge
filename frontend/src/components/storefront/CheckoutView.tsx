"use client";

import React, {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ApiError,
  getInventoryByProduct,
  getProduct,
  submitStorefrontCheckout,
} from "@/lib/api";
import { formatMoney, toNumericAmount } from "@/lib/format";
import {
  buildCheckoutSignature,
  normalizeBuyerEmail,
  normalizeBuyerPhone,
  validateCheckoutField,
  validateCheckoutFields,
  type CheckoutFieldErrors,
  type CheckoutFieldName,
  type CheckoutFormValues,
} from "@/lib/storefrontValidation";
import type {
  InventoryItem,
  Product,
  StorefrontCheckoutResponse,
} from "@/lib/types";
import {
  AlertTriangleIcon,
  CartIcon,
  MinusIcon,
  PlusIcon,
  RefreshIcon,
  StoreIcon,
  TrashIcon,
} from "../Icons";
import { ErrorAlert, LoadingCard } from "../UiPrimitives";
import { getPlaceholderVisual } from "./placeholderTheme";
import { useStorefront } from "./StorefrontProvider";

interface LiveItemState {
  product: Product | null;
  inventory: InventoryItem | null;
  productMissing: boolean;
  inventoryMissing: boolean;
  error: string | null;
}

interface CheckoutAttemptState {
  signature: string;
  token: string;
  lastOutcome: "pending" | "network_error" | "client_error" | "conflict";
}

function generateUuidV4(): string {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.getRandomValues === "function"
  ) {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join(
      ""
    );
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }
  throw new Error("Secure random UUID generation is unavailable.");
}

async function fetchLiveItems(
  storeId: string,
  productIds: string[],
  signal?: AbortSignal
): Promise<Record<string, LiveItemState>> {
  const entries = await Promise.all(
    productIds.map(async (productId): Promise<[string, LiveItemState]> => {
      const [prodRes, invRes] = await Promise.allSettled([
        getProduct(storeId, productId, signal),
        getInventoryByProduct(storeId, productId, signal),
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
            : "Unable to verify stock availability.";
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
    })
  );

  const map: Record<string, LiveItemState> = {};
  for (const [id, state] of entries) {
    map[id] = state;
  }
  return map;
}

export function CheckoutView() {
  const router = useRouter();
  const {
    storeState,
    retryStore,
    hydrated,
    cartEntries,
    setCartQuantity,
    removeFromCart,
    clearCart,
    saveConfirmedOrder,
    announce,
  } = useStorefront();

  const storeId = storeState.status === "ready" ? storeState.store.store_id : "";

  const [formValues, setFormValues] = useState<CheckoutFormValues>({
    name: "",
    phone: "",
    email: "",
    deliveryAddress: "",
  });
  const [touchedFields, setTouchedFields] = useState<
    Partial<Record<CheckoutFieldName, boolean>>
  >({});
  const [fieldErrors, setFieldErrors] = useState<CheckoutFieldErrors>({});

  const [liveByProductId, setLiveByProductId] = useState<
    Record<string, LiveItemState>
  >({});
  const [resolvedKey, setResolvedKey] = useState("");
  const [liveLoadError, setLiveLoadError] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState(0);

  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<{
    message: string;
    kind: "conflict" | "network" | "validation" | "stock" | "unavailable";
  } | null>(null);
  const [redirectingOrderNumber, setRedirectingOrderNumber] = useState<
    string | null
  >(null);

  const attemptRef = useRef<CheckoutAttemptState | null>(null);

  const nameInputRef = useRef<HTMLInputElement>(null);
  const phoneInputRef = useRef<HTMLInputElement>(null);
  const emailInputRef = useRef<HTMLInputElement>(null);
  const addressInputRef = useRef<HTMLTextAreaElement>(null);

  const formHeadingId = useId();
  const nameId = useId();
  const nameHintId = useId();
  const nameErrorId = useId();
  const phoneId = useId();
  const phoneHintId = useId();
  const phoneErrorId = useId();
  const emailId = useId();
  const emailHintId = useId();
  const emailErrorId = useId();
  const addressId = useId();
  const addressHintId = useId();
  const addressErrorId = useId();

  const cartProductKey = useMemo(
    () => cartEntries.map((entry) => entry.product_id).sort().join(","),
    [cartEntries]
  );
  const cartProductIds = useMemo(
    () => (cartProductKey ? cartProductKey.split(",") : []),
    [cartProductKey]
  );
  const queryKey =
    storeId && cartProductIds.length > 0 && !redirectingOrderNumber
      ? `${storeId}:${cartProductKey}:${refreshTick}`
      : "";
  const loadingLive = Boolean(queryKey && resolvedKey !== queryKey);

  useEffect(() => {
    if (!queryKey || !storeId || cartProductIds.length === 0 || redirectingOrderNumber) {
      return;
    }

    const controller = new AbortController();
    const activeKey = queryKey;

    fetchLiveItems(storeId, cartProductIds, controller.signal)
      .then((nextMap) => {
        if (controller.signal.aborted) return;
        setLiveLoadError(null);
        setLiveByProductId(nextMap);
        setResolvedKey(activeKey);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setLiveLoadError(
          err instanceof Error
            ? err.message
            : "Unable to verify latest prices and stock."
        );
        setResolvedKey(activeKey);
      });

    return () => {
      controller.abort();
    };
  }, [queryKey, storeId, cartProductIds, redirectingOrderNumber]);

  const handleFieldChange = useCallback(
    (field: CheckoutFieldName, nextValue: string) => {
      const nextValues = { ...formValues, [field]: nextValue };
      setFormValues(nextValues);
      if (submitError) {
        setSubmitError(null);
      }

      if (fieldErrors[field]) {
        const nextFieldError = validateCheckoutField(field, nextValues);
        setFieldErrors((prev) => {
          const updated = { ...prev };
          if (nextFieldError) {
            updated[field] = nextFieldError;
          } else {
            delete updated[field];
          }
          return updated;
        });
      }
    },
    [formValues, fieldErrors, submitError]
  );

  const handleFieldBlur = useCallback(
    (field: CheckoutFieldName) => {
      setTouchedFields((prev) => ({ ...prev, [field]: true }));
      const nextFieldError = validateCheckoutField(field, formValues);
      setFieldErrors((prev) => {
        const updated = { ...prev };
        if (nextFieldError) {
          updated[field] = nextFieldError;
        } else {
          delete updated[field];
        }
        return updated;
      });
    },
    [formValues]
  );

  const focusFirstInvalidField = useCallback(
    (errors: CheckoutFieldErrors) => {
      if (errors.name) {
        nameInputRef.current?.focus();
      } else if (errors.phone) {
        phoneInputRef.current?.focus();
      } else if (errors.email) {
        emailInputRef.current?.focus();
      } else if (errors.deliveryAddress) {
        addressInputRef.current?.focus();
      }
    },
    []
  );

  const summaryIssues = useMemo(() => {
    const blocking: string[] = [];
    for (const entry of cartEntries) {
      const live = liveByProductId[entry.product_id];
      if (!live) continue;
      if (live.error) {
        blocking.push(
          `${live.product?.name ?? "Item"}: ${live.error}`
        );
      } else if (live.productMissing) {
        blocking.push("An item in your cart is no longer available.");
      } else if (live.product && !live.product.is_active) {
        blocking.push(`${live.product.name} is no longer active.`);
      } else if (live.inventoryMissing || !live.inventory) {
        blocking.push(
          `${live.product?.name ?? "Item"} does not have tracked inventory.`
        );
      } else if (live.inventory.available_quantity <= 0) {
        blocking.push(`${live.product?.name ?? "Item"} is now out of stock.`);
      } else if (entry.quantity > live.inventory.available_quantity) {
        blocking.push(
          `${live.product?.name ?? "Item"} only has ${live.inventory.available_quantity} left in stock (cart has ${entry.quantity}).`
        );
      }
    }
    return blocking;
  }, [cartEntries, liveByProductId]);

  const totalsByCurrency = useMemo(() => {
    const totals = new Map<string, number>();
    for (const entry of cartEntries) {
      const product = liveByProductId[entry.product_id]?.product;
      if (!product || !product.is_active) continue;
      const currency = (product.currency || "INR").toUpperCase();
      totals.set(
        currency,
        (totals.get(currency) ?? 0) +
          toNumericAmount(product.price) * entry.quantity
      );
    }
    return Array.from(totals.entries());
  }, [cartEntries, liveByProductId]);

  const resetCheckoutSession = useCallback(() => {
    attemptRef.current = null;
    setSubmitError(null);
    announce("Started a fresh checkout session.");
  }, [announce]);

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting || storeState.status !== "ready") return;

    if (cartEntries.length === 0) {
      setSubmitError({
        kind: "validation",
        message: "Your cart is empty. Add products before checking out.",
      });
      return;
    }

    const nextErrors = validateCheckoutFields(formValues);
    setTouchedFields({
      name: true,
      phone: true,
      email: true,
      deliveryAddress: true,
    });
    setFieldErrors(nextErrors);

    if (Object.keys(nextErrors).length > 0) {
      setSubmitError({
        kind: "validation",
        message: "Please fix the highlighted buyer details before placing your order.",
      });
      focusFirstInvalidField(nextErrors);
      announce("Form validation failed. Please review your buyer details.");
      return;
    }

    const signature = buildCheckoutSignature({
      storeId,
      values: formValues,
      items: cartEntries,
    });

    const isSameUnchangedNetworkRetry =
      attemptRef.current !== null &&
      attemptRef.current.signature === signature &&
      attemptRef.current.lastOutcome === "network_error";

    let token: string;
    if (
      attemptRef.current !== null &&
      attemptRef.current.signature === signature
    ) {
      token = attemptRef.current.token;
    } else {
      token = generateUuidV4();
      attemptRef.current = {
        signature,
        token,
        lastOutcome: "pending",
      };
    }

    setSubmitting(true);
    setSubmitError(null);

    try {
      // Always fetch authoritative product prices & inventory right before submission,
      // except skip blocking on reduced stock if retrying the exact same payload after an
      // inconclusive network timeout (in case the first request already reserved stock).
      const prevMap = liveByProductId;
      const freshMap = await fetchLiveItems(storeId, cartProductIds);
      setLiveByProductId(freshMap);

      if (!isSameUnchangedNetworkRetry) {
        const stockErrors: string[] = [];
        let priceChanged = false;

        for (const entry of cartEntries) {
          const fresh = freshMap[entry.product_id];
          const prevProduct = prevMap[entry.product_id]?.product;
          if (!fresh) continue;

          if (fresh.error) {
            stockErrors.push(fresh.error);
          } else if (fresh.productMissing || !fresh.product) {
            stockErrors.push("One of the products in your cart was removed.");
          } else if (!fresh.product.is_active) {
            stockErrors.push(`${fresh.product.name} is no longer active.`);
          } else if (fresh.inventoryMissing || !fresh.inventory) {
            stockErrors.push(
              `${fresh.product.name} no longer has tracked inventory.`
            );
          } else if (fresh.inventory.available_quantity <= 0) {
            stockErrors.push(`${fresh.product.name} is now out of stock.`);
          } else if (entry.quantity > fresh.inventory.available_quantity) {
            stockErrors.push(
              `Stock changed for ${fresh.product.name}: only ${fresh.inventory.available_quantity} left (cart has ${entry.quantity}).`
            );
          } else if (
            prevProduct &&
            toNumericAmount(prevProduct.price) !==
              toNumericAmount(fresh.product.price)
          ) {
            priceChanged = true;
          }
        }

        if (stockErrors.length > 0) {
          attemptRef.current = {
            signature,
            token,
            lastOutcome: "client_error",
          };
          setSubmitError({
            kind: "stock",
            message: stockErrors[0],
          });
          announce(stockErrors[0]);
          return;
        }

        if (priceChanged) {
          attemptRef.current = {
            signature,
            token,
            lastOutcome: "client_error",
          };
          const msg =
            "Product prices were updated from the store catalogue. Review the updated summary and click Place Order again to confirm.";
          setSubmitError({
            kind: "stock",
            message: msg,
          });
          announce(msg);
          return;
        }
      }

      const timeoutController = new AbortController();
      const timeoutHandle = window.setTimeout(() => {
        timeoutController.abort(
          new DOMException("Checkout request timed out.", "TimeoutError")
        );
      }, 30_000);

      let confirmation: StorefrontCheckoutResponse;
      try {
        confirmation = await submitStorefrontCheckout(
          {
            checkout_token: token,
            name: formValues.name.trim(),
            phone: normalizeBuyerPhone(formValues.phone),
            email: normalizeBuyerEmail(formValues.email),
            delivery_address: formValues.deliveryAddress.trim(),
            items: cartEntries.map((entry) => ({
              product_id: entry.product_id,
              quantity: entry.quantity,
            })),
          },
          timeoutController.signal
        );
      } finally {
        window.clearTimeout(timeoutHandle);
      }

      saveConfirmedOrder(confirmation);
      attemptRef.current = null;
      setRedirectingOrderNumber(confirmation.order_number);
      clearCart();
      announce(
        `Order ${confirmation.order_number} confirmed. Redirecting to summary.`
      );
      router.push(
        `/shop/orders/${encodeURIComponent(confirmation.order_number)}`
      );
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        attemptRef.current = {
          signature,
          token,
          lastOutcome: "network_error",
        };
        const msg =
          "The checkout request timed out before confirmation was received. Click Place Order to safely retry with the same checkout token without creating a duplicate order.";
        setSubmitError({ kind: "network", message: msg });
        announce(msg);
        return;
      }

      if (err instanceof ApiError) {
        if (err.status === 0 || err.status >= 500) {
          attemptRef.current = {
            signature,
            token,
            lastOutcome: "network_error",
          };
          const msg = `${err.message} Click Place Order to safely retry without duplicating your order.`;
          setSubmitError({ kind: "network", message: msg });
          announce(msg);
          return;
        }

        if (err.status === 409) {
          attemptRef.current = {
            signature,
            token,
            lastOutcome: "conflict",
          };
          setSubmitError({
            kind: "conflict",
            message: `${err.message} Your cart was kept intact so no duplicate order was created.`,
          });
          announce(err.message);
          return;
        }

        if (err.status === 404) {
          attemptRef.current = {
            signature,
            token,
            lastOutcome: "client_error",
          };
          setSubmitError({
            kind: "unavailable",
            message: err.message,
          });
          announce(err.message);
          return;
        }

        if (err.status === 422 || err.status === 400) {
          attemptRef.current = {
            signature,
            token,
            lastOutcome: "client_error",
          };
          setSubmitError({
            kind: err.status === 400 ? "stock" : "validation",
            message: err.message,
          });
          announce(err.message);
          return;
        }

        attemptRef.current = {
          signature,
          token,
          lastOutcome: "client_error",
        };
        setSubmitError({ kind: "validation", message: err.message });
        announce(err.message);
        return;
      }

      attemptRef.current = {
        signature,
        token,
        lastOutcome: "network_error",
      };
      const fallbackMsg =
        err instanceof Error
          ? err.message
          : "An unexpected network error occurred. Click Place Order to retry safely.";
      setSubmitError({ kind: "network", message: fallbackMsg });
      announce(fallbackMsg);
    } finally {
      setSubmitting(false);
    }
  };

  if (redirectingOrderNumber) {
    return (
      <div className="mx-auto max-w-xl rounded-2xl border border-stone-200 bg-white p-8 text-center shadow-xs">
        <h1 className="text-xl font-semibold text-slate-900">
          Order Submitted
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          Opening confirmation for{" "}
          <span className="font-mono font-semibold text-slate-900">
            {redirectingOrderNumber}
          </span>
          ...
        </p>
      </div>
    );
  }

  if (storeState.status === "loading" || !hydrated) {
    return <LoadingCard label="Preparing checkout..." />;
  }

  if (storeState.status === "unavailable") {
    return (
      <section className="mx-auto max-w-xl rounded-2xl border border-stone-200 bg-white p-8 text-center shadow-xs">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-red-50 text-red-600">
          <StoreIcon className="h-6 w-6" />
        </div>
        <h1 className="mt-4 text-xl font-semibold tracking-tight text-slate-900">
          Checkout Unavailable
        </h1>
        <p className="mt-2 text-sm leading-relaxed text-slate-600">
          This demo storefront is currently unavailable. Please return to the
          shop or try again shortly.
        </p>
        <div className="mt-6 flex flex-wrap justify-center gap-3">
          <button
            type="button"
            onClick={retryStore}
            className="inline-flex min-h-10 items-center gap-2 rounded-full bg-slate-900 px-5 py-2 text-sm font-semibold text-white hover:bg-slate-800"
          >
            <RefreshIcon className="h-4 w-4" />
            Try Again
          </button>
          <Link
            href="/shop"
            className="inline-flex min-h-10 items-center rounded-full border border-stone-300 bg-white px-5 py-2 text-sm font-semibold text-slate-700 hover:bg-stone-50"
          >
            Back to Shop
          </Link>
        </div>
      </section>
    );
  }

  if (storeState.status === "error") {
    return (
      <div className="space-y-4">
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
          Checkout
        </h1>
        <ErrorAlert message={storeState.message} onRetry={retryStore} />
      </div>
    );
  }

  if (cartEntries.length === 0) {
    return (
      <section className="mx-auto max-w-xl rounded-2xl border border-dashed border-stone-300 bg-white p-8 text-center shadow-xs">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-stone-100 text-slate-500">
          <CartIcon className="h-5 w-5" />
        </div>
        <h1 className="mt-4 text-xl font-semibold tracking-tight text-slate-900">
          Your cart is empty
        </h1>
        <p className="mt-2 text-sm text-slate-600">
          Add available products from the storefront catalogue before checking
          out.
        </p>
        <Link
          href="/shop"
          className="mt-6 inline-flex min-h-10 items-center justify-center rounded-full bg-slate-900 px-6 py-2.5 text-sm font-semibold text-white transition-colors hover:bg-slate-800"
        >
          Browse Catalogue
        </Link>
      </section>
    );
  }

  const primaryCurrency =
    totalsByCurrency[0]?.[0] ?? storeState.store.default_currency;
  const primaryTotal = totalsByCurrency[0]?.[1];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <Link
            href="/shop"
            className="inline-flex items-center text-xs font-semibold text-slate-600 hover:text-slate-900"
          >
            ← Back to Shop
          </Link>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">
            Checkout
          </h1>
          <p className="mt-1 text-sm text-slate-600">
            Complete your delivery details for{" "}
            <span className="font-medium text-slate-900">
              {storeState.store.name}
            </span>
            . Prices and stock are verified directly on the server.
          </p>
        </div>
      </div>

      {liveLoadError ? (
        <ErrorAlert
          message={liveLoadError}
          onRetry={() => setRefreshTick((t) => t + 1)}
        />
      ) : null}

      {submitError ? (
        <div
          role="alert"
          className="flex flex-col gap-3 rounded-2xl border border-red-200 bg-red-50 px-5 py-4 text-sm text-red-900"
        >
          <div className="flex items-start gap-2.5">
            <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
            <div className="min-w-0 flex-1 space-y-1">
              <p className="font-semibold">
                {submitError.kind === "network"
                  ? "Connection interrupted"
                  : submitError.kind === "conflict"
                    ? "Checkout session conflict"
                    : submitError.kind === "stock"
                      ? "Stock or pricing changed"
                      : "Unable to complete checkout"}
              </p>
              <p className="text-red-800">{submitError.message}</p>
            </div>
          </div>
          {submitError.kind === "conflict" ? (
            <div className="flex flex-wrap gap-2 pl-6">
              <button
                type="button"
                onClick={resetCheckoutSession}
                className="inline-flex min-h-9 items-center rounded-lg border border-red-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-red-800 hover:bg-red-100"
              >
                Start Fresh Checkout Session
              </button>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-12 lg:items-start">
        <section
          aria-labelledby={formHeadingId}
          className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs sm:p-6 lg:col-span-7"
        >
          <h2
            id={formHeadingId}
            className="text-lg font-semibold tracking-tight text-slate-900"
          >
            Buyer &amp; Delivery Details
          </h2>
          <p className="mt-1 text-xs text-slate-500">
            Fields marked with <span aria-hidden="true">*</span>
            <span className="visually-hidden">an asterisk</span> are required.
          </p>

          <form
            method="POST"
            aria-labelledby={formHeadingId}
            onSubmit={handleSubmit}
            noValidate
            className="mt-5 space-y-5"
          >
            <div className="flex flex-col gap-1.5">
              <label
                htmlFor={nameId}
                className="text-sm font-medium text-slate-800"
              >
                Full name{" "}
                <span aria-hidden="true" className="text-red-600">
                  *
                </span>
              </label>
              <span id={nameHintId} className="text-xs text-slate-500">
                Enter the recipient&apos;s full name for the order.
              </span>
              <input
                ref={nameInputRef}
                id={nameId}
                name="name"
                type="text"
                required
                maxLength={255}
                autoComplete="name"
                enterKeyHint="next"
                value={formValues.name}
                onChange={(event) =>
                  handleFieldChange("name", event.target.value)
                }
                onBlur={() => handleFieldBlur("name")}
                aria-invalid={
                  touchedFields.name && fieldErrors.name ? "true" : "false"
                }
                aria-describedby={
                  fieldErrors.name ? `${nameHintId} ${nameErrorId}` : nameHintId
                }
                className={`min-h-12 w-full rounded-xl border bg-white px-3.5 py-2.5 text-base text-slate-900 placeholder:text-slate-400 ${
                  fieldErrors.name
                    ? "border-red-500 bg-red-50/40"
                    : "border-stone-300 focus:border-red-600"
                }`}
                placeholder="Aarav Sharma"
              />
              {fieldErrors.name ? (
                <p
                  id={nameErrorId}
                  className="text-xs font-medium text-red-700"
                >
                  {fieldErrors.name}
                </p>
              ) : null}
            </div>

            <div className="flex flex-col gap-1.5">
              <label
                htmlFor={phoneId}
                className="text-sm font-medium text-slate-800"
              >
                Phone number{" "}
                <span aria-hidden="true" className="text-red-600">
                  *
                </span>
              </label>
              <span id={phoneHintId} className="text-xs text-slate-500">
                7–15 digits with optional country code, e.g. +91 9876543210.
              </span>
              <input
                ref={phoneInputRef}
                id={phoneId}
                name="phone"
                type="tel"
                inputMode="tel"
                required
                maxLength={32}
                autoComplete="tel"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                enterKeyHint="next"
                value={formValues.phone}
                onChange={(event) =>
                  handleFieldChange("phone", event.target.value)
                }
                onBlur={() => handleFieldBlur("phone")}
                aria-invalid={
                  touchedFields.phone && fieldErrors.phone ? "true" : "false"
                }
                aria-describedby={
                  fieldErrors.phone
                    ? `${phoneHintId} ${phoneErrorId}`
                    : phoneHintId
                }
                className={`min-h-12 w-full rounded-xl border bg-white px-3.5 py-2.5 text-base text-slate-900 placeholder:text-slate-400 ${
                  fieldErrors.phone
                    ? "border-red-500 bg-red-50/40"
                    : "border-stone-300 focus:border-red-600"
                }`}
                placeholder="+91 98765 43210"
              />
              {fieldErrors.phone ? (
                <p
                  id={phoneErrorId}
                  className="text-xs font-medium text-red-700"
                >
                  {fieldErrors.phone}
                </p>
              ) : null}
            </div>

            <div className="flex flex-col gap-1.5">
              <label
                htmlFor={emailId}
                className="text-sm font-medium text-slate-800"
              >
                Email address{" "}
                <span className="text-xs font-normal text-slate-500">
                  (optional)
                </span>
              </label>
              <span id={emailHintId} className="text-xs text-slate-500">
                Format: you@example.com
              </span>
              <input
                ref={emailInputRef}
                id={emailId}
                name="email"
                type="email"
                maxLength={320}
                autoComplete="email"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                enterKeyHint="next"
                value={formValues.email}
                onChange={(event) =>
                  handleFieldChange("email", event.target.value)
                }
                onBlur={() => handleFieldBlur("email")}
                aria-invalid={
                  touchedFields.email && fieldErrors.email ? "true" : "false"
                }
                aria-describedby={
                  fieldErrors.email
                    ? `${emailHintId} ${emailErrorId}`
                    : emailHintId
                }
                className={`min-h-12 w-full rounded-xl border bg-white px-3.5 py-2.5 text-base text-slate-900 placeholder:text-slate-400 ${
                  fieldErrors.email
                    ? "border-red-500 bg-red-50/40"
                    : "border-stone-300 focus:border-red-600"
                }`}
                placeholder="you@example.com"
              />
              {fieldErrors.email ? (
                <p
                  id={emailErrorId}
                  className="text-xs font-medium text-red-700"
                >
                  {fieldErrors.email}
                </p>
              ) : null}
            </div>

            <div className="flex flex-col gap-1.5">
              <label
                htmlFor={addressId}
                className="text-sm font-medium text-slate-800"
              >
                Delivery address{" "}
                <span aria-hidden="true" className="text-red-600">
                  *
                </span>
              </label>
              <span id={addressHintId} className="text-xs text-slate-500">
                Include building, street, landmark, city, and PIN/postal code.
              </span>
              <textarea
                ref={addressInputRef}
                id={addressId}
                name="delivery_address"
                required
                rows={3}
                maxLength={1000}
                autoComplete="street-address"
                value={formValues.deliveryAddress}
                onChange={(event) =>
                  handleFieldChange("deliveryAddress", event.target.value)
                }
                onBlur={() => handleFieldBlur("deliveryAddress")}
                aria-invalid={
                  touchedFields.deliveryAddress && fieldErrors.deliveryAddress
                    ? "true"
                    : "false"
                }
                aria-describedby={
                  fieldErrors.deliveryAddress
                    ? `${addressHintId} ${addressErrorId}`
                    : addressHintId
                }
                className={`min-h-24 w-full rounded-xl border bg-white px-3.5 py-2.5 text-base text-slate-900 placeholder:text-slate-400 ${
                  fieldErrors.deliveryAddress
                    ? "border-red-500 bg-red-50/40"
                    : "border-stone-300 focus:border-red-600"
                }`}
                placeholder="42 MG Road, Indiranagar, Bengaluru 560038"
              />
              {fieldErrors.deliveryAddress ? (
                <p
                  id={addressErrorId}
                  className="text-xs font-medium text-red-700"
                >
                  {fieldErrors.deliveryAddress}
                </p>
              ) : null}
            </div>

            <div className="border-t border-stone-200 pt-5">
              <button
                type="submit"
                disabled={submitting || summaryIssues.length > 0}
                className="inline-flex min-h-12 w-full items-center justify-center rounded-full bg-slate-900 px-6 py-3 text-base font-semibold text-white shadow-xs transition-colors hover:bg-slate-800 disabled:cursor-not-allowed disabled:bg-stone-300 disabled:text-stone-600"
              >
                {submitting
                  ? "Placing Order..."
                  : primaryTotal !== undefined
                    ? `Place Order · ${formatMoney(primaryTotal, primaryCurrency)}`
                    : "Place Order"}
              </button>
              <p className="mt-2.5 text-center text-xs text-slate-500">
                Totals and stock availability are always verified server-side at
                submission.
              </p>
            </div>
          </form>
        </section>

        <aside
          aria-label="Order summary"
          className="rounded-2xl border border-stone-200 bg-white p-5 shadow-xs sm:p-6 lg:col-span-5"
        >
          <div className="flex items-center justify-between gap-3 border-b border-stone-200 pb-4">
            <div>
              <h2 className="text-lg font-semibold tracking-tight text-slate-900">
                Order Summary
              </h2>
              <p className="mt-0.5 text-xs text-slate-500">
                Live prices &amp; stock from {storeState.store.name}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setRefreshTick((t) => t + 1)}
              disabled={loadingLive || submitting}
              aria-label="Refresh prices and stock"
              className="inline-flex h-9 w-9 items-center justify-center rounded-lg border border-stone-200 text-slate-600 transition-colors hover:bg-stone-50 hover:text-slate-900 disabled:opacity-50"
            >
              <RefreshIcon
                className={`h-4 w-4 ${loadingLive ? "animate-spin" : ""}`}
              />
            </button>
          </div>

          {summaryIssues.length > 0 ? (
            <div
              role="alert"
              className="mt-4 space-y-1 rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-3 text-xs text-amber-950"
            >
              <p className="font-semibold">Action required before placing order</p>
              <ul className="list-disc space-y-0.5 pl-4">
                {summaryIssues.map((issue) => (
                  <li key={issue}>{issue}</li>
                ))}
              </ul>
            </div>
          ) : null}

          <ul role="list" className="divide-y divide-stone-200">
            {cartEntries.map((entry) => {
              const live = liveByProductId[entry.product_id];
              const product = live?.product ?? null;
              const inventory = live?.inventory ?? null;
              const availableQty = inventory?.available_quantity ?? 0;
              const hasTrackedStock =
                Boolean(inventory) && !live?.inventoryMissing;
              const maxAllowed =
                product && product.is_active && hasTrackedStock
                  ? availableQty
                  : 0;
              const exceedsStock =
                Boolean(live) &&
                !live.error &&
                maxAllowed > 0 &&
                entry.quantity > maxAllowed;
              const unavailable =
                Boolean(live) &&
                !live.error &&
                (live.productMissing ||
                  !product?.is_active ||
                  !hasTrackedStock ||
                  availableQty <= 0);
              const canIncrement =
                Boolean(live) &&
                !live.error &&
                maxAllowed > 0 &&
                entry.quantity < maxAllowed;

              const visual = getPlaceholderVisual(
                product?.category ?? null,
                product?.name ?? entry.product_id
              );

              return (
                <li key={entry.product_id} className="py-4">
                  <div className="flex gap-3">
                    <div
                      aria-hidden="true"
                      className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-xl border border-stone-200 bg-gradient-to-br ${visual.surfaceClass} text-xs font-bold tracking-wider text-slate-700`}
                    >
                      {visual.monogram}
                    </div>

                    <div className="min-w-0 flex-1">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="truncate text-sm font-semibold text-slate-900">
                            {product
                              ? product.name
                              : live?.productMissing
                                ? "Removed Product"
                                : loadingLive
                                  ? "Loading product..."
                                  : "Product unavailable"}
                          </p>
                          {product ? (
                            <p className="mt-0.5 text-xs text-slate-500">
                              Unit: {formatMoney(product.price, product.currency)}{" "}
                              <span className="font-mono text-[11px]">
                                {product.currency}
                              </span>
                            </p>
                          ) : null}
                        </div>

                        <button
                          type="button"
                          disabled={submitting}
                          onClick={() => {
                            removeFromCart(entry.product_id);
                            announce(
                              `Removed ${product?.name ?? "item"} from cart.`
                            );
                          }}
                          aria-label={`Remove ${product?.name ?? "item"}`}
                          className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-red-50 hover:text-red-600 disabled:opacity-40"
                        >
                          <TrashIcon className="h-4 w-4" />
                        </button>
                      </div>

                      {unavailable ? (
                        <p className="mt-1.5 text-xs font-medium text-red-700">
                          {live?.productMissing
                            ? "Product removed from store"
                            : !product?.is_active
                              ? "Product is inactive"
                              : !hasTrackedStock
                                ? "Stock tracking unavailable"
                                : "Out of stock"}
                        </p>
                      ) : exceedsStock ? (
                        <div className="mt-1.5 flex flex-wrap items-center gap-2 text-xs text-amber-900">
                          <span className="font-medium">
                            Only {maxAllowed} available
                          </span>
                          <button
                            type="button"
                            disabled={submitting}
                            onClick={() => {
                              setCartQuantity(
                                entry.product_id,
                                maxAllowed,
                                maxAllowed
                              );
                            }}
                            className="font-semibold underline underline-offset-2"
                          >
                            Adjust to {maxAllowed}
                          </button>
                        </div>
                      ) : inventory ? (
                        <p className="mt-1 text-xs text-slate-500">
                          {inventory.available_quantity} in stock
                        </p>
                      ) : null}

                      <div className="mt-2.5 flex items-center justify-between gap-2">
                        <div className="inline-flex items-center rounded-full border border-stone-200 bg-stone-50 p-0.5">
                          <button
                            type="button"
                            disabled={submitting}
                            onClick={() =>
                              setCartQuantity(
                                entry.product_id,
                                entry.quantity - 1,
                                maxAllowed > 0 ? maxAllowed : undefined
                              )
                            }
                            aria-label={`Decrease quantity of ${product?.name ?? "item"}`}
                            className="inline-flex h-8 w-8 items-center justify-center rounded-full text-slate-700 hover:bg-white disabled:opacity-40"
                          >
                            <MinusIcon className="h-3.5 w-3.5" />
                          </button>
                          <span className="min-w-8 text-center text-xs font-semibold tabular-nums text-slate-900">
                            {entry.quantity}
                          </span>
                          <button
                            type="button"
                            disabled={submitting || !canIncrement}
                            onClick={() =>
                              setCartQuantity(
                                entry.product_id,
                                entry.quantity + 1,
                                maxAllowed
                              )
                            }
                            aria-label={`Increase quantity of ${product?.name ?? "item"}`}
                            className="inline-flex h-8 w-8 items-center justify-center rounded-full text-slate-700 hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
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

          <div className="mt-2 space-y-2 border-t border-stone-200 pt-4">
            {totalsByCurrency.length > 0 ? (
              totalsByCurrency.map(([currency, total]) => (
                <div
                  key={currency}
                  className="flex items-center justify-between gap-3"
                >
                  <span className="text-sm font-semibold text-slate-700">
                    Order Total ({currency})
                  </span>
                  <span className="text-lg font-bold tabular-nums text-slate-900">
                    {formatMoney(total, currency)}
                  </span>
                </div>
              ))
            ) : (
              <div className="flex items-center justify-between gap-3">
                <span className="text-sm font-semibold text-slate-700">
                  Order Total
                </span>
                <span className="text-lg font-bold text-slate-900">—</span>
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
