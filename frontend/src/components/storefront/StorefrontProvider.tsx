"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
} from "react";
import { getDemoStore } from "@/lib/api";
import type { DemoStoreInfo, StorefrontCheckoutResponse } from "@/lib/types";

const CART_STORAGE_PREFIX = "kartai.storefront.cart.";
const CONFIRMATION_STORAGE_PREFIX = "kartai.storefront.order.";
const CART_CHANGE_EVENT = "kartai:storefront-cart-change";

export interface CartEntry {
  product_id: string;
  quantity: number;
}

export type StorefrontStoreState =
  | { status: "loading" }
  | { status: "ready"; store: DemoStoreInfo }
  | { status: "unavailable" }
  | { status: "error"; message: string };

interface StorefrontContextValue {
  storeState: StorefrontStoreState;
  retryStore: () => void;
  hydrated: boolean;
  cartEntries: CartEntry[];
  cartItemCount: number;
  getCartQuantity: (productId: string) => number;
  addToCart: (
    productId: string,
    maxAvailableStock: number,
    quantityToAdd?: number
  ) => boolean;
  setCartQuantity: (
    productId: string,
    nextQuantity: number,
    maxAvailableStock?: number
  ) => void;
  removeFromCart: (productId: string) => void;
  clearCart: () => void;
  cartOpen: boolean;
  openCart: () => void;
  closeCart: () => void;
  saveConfirmedOrder: (order: StorefrontCheckoutResponse) => void;
  getConfirmedOrder: (orderNumber: string) => StorefrontCheckoutResponse | null;
  announcement: string;
  announce: (message: string) => void;
}

const StorefrontContext = createContext<StorefrontContextValue | null>(null);

const EMPTY_CART: CartEntry[] = [];

// Referentially stable snapshot cache for useSyncExternalStore.
let cachedStorageKey = "";
let cachedRawValue: string | null = null;
let cachedParsedCart: CartEntry[] = EMPTY_CART;

function subscribeHydration() {
  return () => {};
}

function getCartStorageKey(storeId: string): string {
  return `${CART_STORAGE_PREFIX}${storeId}`;
}

function sanitizeCartEntries(raw: unknown): CartEntry[] {
  if (!Array.isArray(raw)) return EMPTY_CART;

  const merged = new Map<string, number>();
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const candidate = item as { product_id?: unknown; quantity?: unknown };
    if (typeof candidate.product_id !== "string") continue;
    const productId = candidate.product_id.trim();
    if (!productId) continue;
    if (
      typeof candidate.quantity !== "number" ||
      !Number.isSafeInteger(candidate.quantity) ||
      candidate.quantity <= 0
    ) {
      continue;
    }
    merged.set(productId, (merged.get(productId) ?? 0) + candidate.quantity);
  }

  if (merged.size === 0) return EMPTY_CART;
  return Array.from(merged.entries()).map(([product_id, quantity]) => ({
    product_id,
    quantity,
  }));
}

function readCartSnapshot(storeId: string): CartEntry[] {
  if (!storeId) return EMPTY_CART;
  const key = getCartStorageKey(storeId);
  try {
    const raw = window.localStorage.getItem(key);
    if (key === cachedStorageKey && raw === cachedRawValue) {
      return cachedParsedCart;
    }
    cachedStorageKey = key;
    cachedRawValue = raw;
    if (!raw) {
      cachedParsedCart = EMPTY_CART;
      return EMPTY_CART;
    }
    cachedParsedCart = sanitizeCartEntries(JSON.parse(raw));
    return cachedParsedCart;
  } catch {
    return EMPTY_CART;
  }
}

function writeCartSnapshot(storeId: string, entries: CartEntry[]) {
  if (!storeId) return;
  const key = getCartStorageKey(storeId);
  const minimalPayload = entries
    .filter(
      (entry) =>
        Boolean(entry.product_id) &&
        Number.isSafeInteger(entry.quantity) &&
        entry.quantity > 0
    )
    .map((entry) => ({
      product_id: entry.product_id,
      quantity: entry.quantity,
    }));

  try {
    if (minimalPayload.length === 0) {
      window.localStorage.removeItem(key);
      cachedStorageKey = key;
      cachedRawValue = null;
      cachedParsedCart = EMPTY_CART;
    } else {
      const serialized = JSON.stringify(minimalPayload);
      window.localStorage.setItem(key, serialized);
      cachedStorageKey = key;
      cachedRawValue = serialized;
      cachedParsedCart = minimalPayload;
    }
  } catch {
    // Ignore storage quota or private browsing errors cleanly.
  }

  window.dispatchEvent(new Event(CART_CHANGE_EVENT));
}

export function StorefrontProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  const hydrated = useSyncExternalStore(
    subscribeHydration,
    () => true,
    () => false
  );

  const [storeState, setStoreState] = useState<StorefrontStoreState>({
    status: "loading",
  });
  const [storeAttempt, setStoreAttempt] = useState(0);
  const [cartOpen, setCartOpen] = useState(false);
  const [confirmedOrders, setConfirmedOrders] = useState<
    Record<string, StorefrontCheckoutResponse>
  >({});
  const [announcement, setAnnouncement] = useState("");

  useEffect(() => {
    const controller = new AbortController();

    getDemoStore(controller.signal)
      .then((info) => {
        if (controller.signal.aborted) return;
        if (!info) {
          setStoreState({ status: "unavailable" });
          return;
        }
        setStoreState({ status: "ready", store: info });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        setStoreState({
          status: "error",
          message:
            error instanceof Error
              ? error.message
              : "Unable to load storefront configuration.",
        });
      });

    return () => {
      controller.abort();
    };
  }, [storeAttempt]);

  const resolvedStoreId =
    storeState.status === "ready" ? storeState.store.store_id : "";

  const subscribeCart = useCallback(
    (onStoreChange: () => void) => {
      const handleStorage = (event: StorageEvent) => {
        if (
          !resolvedStoreId ||
          event.key === null ||
          event.key === getCartStorageKey(resolvedStoreId)
        ) {
          onStoreChange();
        }
      };
      window.addEventListener("storage", handleStorage);
      window.addEventListener(CART_CHANGE_EVENT, onStoreChange);
      return () => {
        window.removeEventListener("storage", handleStorage);
        window.removeEventListener(CART_CHANGE_EVENT, onStoreChange);
      };
    },
    [resolvedStoreId]
  );

  const cartEntries = useSyncExternalStore(
    subscribeCart,
    () => readCartSnapshot(resolvedStoreId),
    () => EMPTY_CART
  );

  const retryStore = useCallback(() => {
    setStoreState({ status: "loading" });
    setStoreAttempt((prev) => prev + 1);
  }, []);

  const announce = useCallback((message: string) => {
    setAnnouncement(message);
  }, []);

  const getCartQuantity = useCallback(
    (productId: string) => {
      const found = cartEntries.find((entry) => entry.product_id === productId);
      return found?.quantity ?? 0;
    },
    [cartEntries]
  );

  const addToCart = useCallback(
    (productId: string, maxAvailableStock: number, quantityToAdd = 1): boolean => {
      if (
        !resolvedStoreId ||
        !Number.isSafeInteger(maxAvailableStock) ||
        maxAvailableStock <= 0 ||
        !Number.isSafeInteger(quantityToAdd) ||
        quantityToAdd <= 0
      ) {
        return false;
      }

      const current = readCartSnapshot(resolvedStoreId);
      const existing = current.find((entry) => entry.product_id === productId);
      const currentQty = existing?.quantity ?? 0;
      if (currentQty >= maxAvailableStock) {
        return false;
      }

      const nextQty = Math.min(currentQty + quantityToAdd, maxAvailableStock);
      const nextEntries = existing
        ? current.map((entry) =>
            entry.product_id === productId
              ? { product_id: entry.product_id, quantity: nextQty }
              : entry
          )
        : [...current, { product_id: productId, quantity: nextQty }];

      writeCartSnapshot(resolvedStoreId, nextEntries);
      return true;
    },
    [resolvedStoreId]
  );

  const setCartQuantity = useCallback(
    (productId: string, nextQuantity: number, maxAvailableStock?: number) => {
      if (!resolvedStoreId) return;
      const current = readCartSnapshot(resolvedStoreId);

      if (!Number.isSafeInteger(nextQuantity) || nextQuantity <= 0) {
        writeCartSnapshot(
          resolvedStoreId,
          current.filter((entry) => entry.product_id !== productId)
        );
        return;
      }

      const existing = current.find((entry) => entry.product_id === productId);
      const currentQty = existing?.quantity ?? 0;

      let boundedQty = nextQuantity;
      if (maxAvailableStock !== undefined) {
        if (!Number.isSafeInteger(maxAvailableStock) || maxAvailableStock <= 0) {
          // Allow reducing or removing, block increasing beyond zero available stock.
          boundedQty = Math.min(currentQty, nextQuantity);
        } else if (nextQuantity > maxAvailableStock) {
          boundedQty = maxAvailableStock;
        }
      }

      if (boundedQty <= 0) {
        writeCartSnapshot(
          resolvedStoreId,
          current.filter((entry) => entry.product_id !== productId)
        );
        return;
      }

      const nextEntries = existing
        ? current.map((entry) =>
            entry.product_id === productId
              ? { product_id: entry.product_id, quantity: boundedQty }
              : entry
          )
        : [...current, { product_id: productId, quantity: boundedQty }];

      writeCartSnapshot(resolvedStoreId, nextEntries);
    },
    [resolvedStoreId]
  );

  const removeFromCart = useCallback(
    (productId: string) => {
      if (!resolvedStoreId) return;
      const current = readCartSnapshot(resolvedStoreId);
      writeCartSnapshot(
        resolvedStoreId,
        current.filter((entry) => entry.product_id !== productId)
      );
    },
    [resolvedStoreId]
  );

  const clearCart = useCallback(() => {
    if (!resolvedStoreId) return;
    writeCartSnapshot(resolvedStoreId, EMPTY_CART);
  }, [resolvedStoreId]);

  const cartItemCount = useMemo(
    () => cartEntries.reduce((sum, entry) => sum + entry.quantity, 0),
    [cartEntries]
  );

  const openCart = useCallback(() => setCartOpen(true), []);
  const closeCart = useCallback(() => setCartOpen(false), []);

  const saveConfirmedOrder = useCallback(
    (order: StorefrontCheckoutResponse) => {
      // Persist only PII-free checkout confirmation fields.
      const sanitized: StorefrontCheckoutResponse = {
        order_id: order.order_id,
        order_number: order.order_number,
        status: order.status,
        total_amount: order.total_amount,
        currency: order.currency,
        placed_at: order.placed_at,
        items: order.items.map((item) => ({
          product_id: item.product_id,
          product_name: item.product_name,
          sku: item.sku,
          unit_price: item.unit_price,
          quantity: item.quantity,
          line_total: item.line_total,
        })),
      };

      setConfirmedOrders((prev) => ({
        ...prev,
        [sanitized.order_number]: sanitized,
      }));

      try {
        window.sessionStorage.setItem(
          `${CONFIRMATION_STORAGE_PREFIX}${encodeURIComponent(sanitized.order_number)}`,
          JSON.stringify(sanitized)
        );
      } catch {
        // Ignore storage quota or private browsing errors cleanly.
      }
    },
    []
  );

  const getConfirmedOrder = useCallback(
    (orderNumber: string): StorefrontCheckoutResponse | null => {
      const normalized = orderNumber.trim();
      if (!normalized) return null;
      if (confirmedOrders[normalized]) {
        return confirmedOrders[normalized];
      }
      try {
        const raw = window.sessionStorage.getItem(
          `${CONFIRMATION_STORAGE_PREFIX}${encodeURIComponent(normalized)}`
        );
        if (!raw) return null;
        const parsed = JSON.parse(raw) as Partial<StorefrontCheckoutResponse>;
        if (
          !parsed ||
          typeof parsed.order_id !== "string" ||
          typeof parsed.order_number !== "string" ||
          !Array.isArray(parsed.items)
        ) {
          return null;
        }
        return parsed as StorefrontCheckoutResponse;
      } catch {
        return null;
      }
    },
    [confirmedOrders]
  );

  return (
    <StorefrontContext.Provider
      value={{
        storeState,
        retryStore,
        hydrated,
        cartEntries,
        cartItemCount,
        getCartQuantity,
        addToCart,
        setCartQuantity,
        removeFromCart,
        clearCart,
        cartOpen,
        openCart,
        closeCart,
        saveConfirmedOrder,
        getConfirmedOrder,
        announcement,
        announce,
      }}
    >
      {children}
      <div
        aria-live="polite"
        aria-atomic="true"
        className="visually-hidden"
      >
        {announcement}
      </div>
    </StorefrontContext.Provider>
  );
}

export function useStorefront(): StorefrontContextValue {
  const ctx = useContext(StorefrontContext);
  if (!ctx) {
    throw new Error("useStorefront must be used inside StorefrontProvider.");
  }
  return ctx;
}
