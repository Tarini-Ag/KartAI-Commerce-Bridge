"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useId,
  useState,
  useSyncExternalStore,
} from "react";
import { API_URL, getDbHealth, getDemoStore, getHealth } from "@/lib/api";
import { isValidUuid, shortUuid } from "@/lib/format";
import type {
  DbHealthResponse,
  DemoStoreInfo,
  HealthResponse,
} from "@/lib/types";
import { ModalDialog } from "./ModalDialog";

const STORE_ID_STORAGE_KEY = "kartai.store_id";
const DEMO_DISCONNECTED_KEY = "kartai.demo_disconnected";
const STORE_CHANGE_EVENT = "kartai:store-id-change";
const ENV_STORE_ID = process.env.NEXT_PUBLIC_STORE_ID?.trim() || "";

export type HealthState =
  | { kind: "checking" }
  | {
      kind: "online";
      payload: HealthResponse;
      latencyMs: number;
      db: DbHealthResponse | null;
      dbError: string | null;
    }
  | { kind: "offline"; message: string };

interface StoreContextValue {
  storeId: string;
  hydrated: boolean;
  demoStore: DemoStoreInfo | null;
  demoChecking: boolean;
  isDemoStoreActive: boolean;
  setStoreId: (nextId: string) => void;
  connectDemoStore: () => void;
  clearStoreId: () => void;
  openStoreModal: () => void;
  health: HealthState;
  recheckHealth: () => Promise<void>;
}

const StoreContext = createContext<StoreContextValue | null>(null);

function subscribeHydration() {
  return () => {};
}

function subscribeStoreId(onStoreChange: () => void) {
  window.addEventListener("storage", onStoreChange);
  window.addEventListener(STORE_CHANGE_EVENT, onStoreChange);
  return () => {
    window.removeEventListener("storage", onStoreChange);
    window.removeEventListener(STORE_CHANGE_EVENT, onStoreChange);
  };
}

function getStoreIdSnapshot(): string {
  try {
    const saved = window.localStorage.getItem(STORE_ID_STORAGE_KEY)?.trim() || "";
    if (saved && isValidUuid(saved)) {
      return saved;
    }
  } catch {
    // Ignore storage access errors.
  }
  return ENV_STORE_ID && isValidUuid(ENV_STORE_ID) ? ENV_STORE_ID : "";
}

function getServerStoreIdSnapshot(): string {
  return "";
}

async function probeHealth(signal?: AbortSignal): Promise<HealthState> {
  try {
    const { payload, latencyMs } = await getHealth(signal);
    let db: DbHealthResponse | null = null;
    let dbError: string | null = null;
    try {
      db = await getDbHealth(signal);
    } catch (error) {
      dbError =
        error instanceof Error ? error.message : "Database check failed";
    }
    return { kind: "online", payload, latencyMs, db, dbError };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      return { kind: "checking" };
    }
    return {
      kind: "offline",
      message:
        error instanceof Error ? error.message : "Unable to reach backend",
    };
  }
}

async function probeDemoStore(
  signal?: AbortSignal
): Promise<DemoStoreInfo | null> {
  try {
    return await getDemoStore(signal);
  } catch {
    return null;
  }
}

export function StoreProvider({ children }: { children: React.ReactNode }) {
  const hydrated = useSyncExternalStore(
    subscribeHydration,
    () => true,
    () => false
  );
  const storeId = useSyncExternalStore(
    subscribeStoreId,
    getStoreIdSnapshot,
    getServerStoreIdSnapshot
  );

  const [demoStore, setDemoStore] = useState<DemoStoreInfo | null>(null);
  const [demoChecked, setDemoChecked] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [draftId, setDraftId] = useState("");
  const [draftError, setDraftError] = useState<string | null>(null);
  const [health, setHealth] = useState<HealthState>({ kind: "checking" });

  const inputId = useId();
  const hintId = useId();
  const errorId = useId();

  const applyStoreId = useCallback((nextId: string) => {
    const trimmed = nextId.trim();
    if (!isValidUuid(trimmed)) {
      throw new Error("Enter a valid store UUID (e.g. 8-4-4-4-12 hex format).");
    }
    try {
      window.localStorage.setItem(STORE_ID_STORAGE_KEY, trimmed);
      window.localStorage.removeItem(DEMO_DISCONNECTED_KEY);
    } catch {
      // Ignore storage quota / privacy mode errors cleanly.
    }
    window.dispatchEvent(new Event(STORE_CHANGE_EVENT));
  }, []);

  const syncDemoStoreResult = useCallback(
    (info: DemoStoreInfo | null) => {
      setDemoStore(info);
      setDemoChecked(true);
      if (info) {
        let existingId = "";
        let disconnected = false;
        try {
          existingId =
            window.localStorage.getItem(STORE_ID_STORAGE_KEY)?.trim() || "";
          disconnected =
            window.localStorage.getItem(DEMO_DISCONNECTED_KEY) === "1";
        } catch {
          // Ignore storage errors cleanly.
        }
        if (!existingId && !disconnected) {
          applyStoreId(info.store_id);
        }
      }
    },
    [applyStoreId]
  );

  const recheckHealth = useCallback(async () => {
    setHealth({ kind: "checking" });
    const [nextState, demoInfo] = await Promise.all([
      probeHealth(),
      probeDemoStore(),
    ]);
    setHealth(nextState);
    syncDemoStoreResult(demoInfo);
  }, [syncDemoStoreResult]);

  useEffect(() => {
    const controller = new AbortController();
    void probeHealth(controller.signal).then((nextState) => {
      if (!controller.signal.aborted) {
        setHealth(nextState);
      }
    });
    void probeDemoStore(controller.signal).then((demoInfo) => {
      if (!controller.signal.aborted) {
        syncDemoStoreResult(demoInfo);
      }
    });
    return () => {
      controller.abort();
    };
  }, [syncDemoStoreResult]);

  const connectDemoStore = useCallback(() => {
    if (!demoStore) return;
    applyStoreId(demoStore.store_id);
  }, [applyStoreId, demoStore]);

  const clearStoreId = useCallback(() => {
    try {
      window.localStorage.removeItem(STORE_ID_STORAGE_KEY);
      window.localStorage.setItem(DEMO_DISCONNECTED_KEY, "1");
    } catch {
      // Ignore storage errors cleanly.
    }
    window.dispatchEvent(new Event(STORE_CHANGE_EVENT));
  }, []);

  const openStoreModal = useCallback(() => {
    setDraftId(storeId);
    setDraftError(null);
    setModalOpen(true);
  }, [storeId]);

  const handleSaveModal = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const cleaned = draftId.trim();
    if (!cleaned) {
      setDraftError("Store UUID is required to scope API requests.");
      return;
    }
    if (!isValidUuid(cleaned)) {
      setDraftError("Invalid UUID format. Expected 8-4-4-4-12 hexadecimal UUID.");
      return;
    }
    applyStoreId(cleaned);
    setDraftError(null);
    setModalOpen(false);
  };

  const isDemoStoreActive = Boolean(
    demoStore && storeId && storeId.toLowerCase() === demoStore.store_id.toLowerCase()
  );

  return (
    <StoreContext.Provider
      value={{
        storeId,
        hydrated,
        demoStore,
        demoChecking: !demoChecked,
        isDemoStoreActive,
        setStoreId: applyStoreId,
        connectDemoStore,
        clearStoreId,
        openStoreModal,
        health,
        recheckHealth,
      }}
    >
      {children}

      <ModalDialog
        open={modalOpen}
        onClose={() => setModalOpen(false)}
        title="Store Connection"
        subtitle={`Scope all API calls sent to ${API_URL}`}
      >
        <div className="space-y-5">
          {demoStore ? (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-slate-900">
                      {demoStore.name}
                    </span>
                    <span className="rounded-full bg-red-50 px-2 py-0.5 text-[11px] font-medium text-red-700 ring-1 ring-inset ring-red-600/20">
                      Local Demo
                    </span>
                  </div>
                  <p className="mt-1 text-xs text-slate-600">
                    Currency: {demoStore.default_currency} · Timezone:{" "}
                    {demoStore.timezone}
                  </p>
                  <p className="mt-1 font-mono text-[11px] text-slate-500">
                    ID: {shortUuid(demoStore.store_id)}
                  </p>
                </div>

                {isDemoStoreActive ? (
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-700 ring-1 ring-inset ring-emerald-600/20">
                    <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                    Connected
                  </span>
                ) : (
                  <button
                    type="button"
                    autoFocus
                    onClick={() => {
                      connectDemoStore();
                      setModalOpen(false);
                    }}
                    className="min-h-9 rounded-lg bg-red-600 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-red-700"
                  >
                    Connect Demo Store
                  </button>
                )}
              </div>
            </div>
          ) : (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-xs leading-relaxed text-slate-600">
              No server-configured local demo store was detected at{" "}
              <code className="font-mono text-slate-800">/api/v1/demo-store</code>
              . Run{" "}
              <code className="font-mono text-slate-800">
                python scripts/seed_demo_store.py --configure-env
              </code>{" "}
              in <code className="font-mono text-slate-800">backend/</code> and
              restart the API server, or enter a custom Store UUID below.
            </div>
          )}

          <form onSubmit={handleSaveModal} className="space-y-4" noValidate>
            <div>
              <label
                htmlFor={inputId}
                className="block text-sm font-medium text-slate-800"
              >
                {demoStore ? "Or connect a custom Store UUID" : "Store UUID"}{" "}
                <span aria-hidden="true" className="text-red-600">
                  *
                </span>
              </label>
              <p id={hintId} className="mt-1 text-xs text-slate-500">
                Preserves strict store-level API isolation. Saved locally in your
                browser.
              </p>
              <input
                id={inputId}
                name="store_id"
                type="text"
                required
                autoFocus={!demoStore}
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
                value={draftId}
                onChange={(event) => {
                  setDraftId(event.target.value);
                  if (draftError) setDraftError(null);
                }}
                placeholder="00000000-0000-0000-0000-000000000000"
                aria-invalid={draftError ? "true" : undefined}
                aria-describedby={draftError ? `${hintId} ${errorId}` : hintId}
                className="mt-2 block min-h-11 w-full rounded-lg border border-slate-300 bg-white px-3.5 py-2 font-mono text-sm text-slate-900 placeholder:text-slate-400 focus:border-red-600"
              />
              {draftError ? (
                <p
                  id={errorId}
                  role="alert"
                  className="mt-1.5 text-xs font-medium text-red-600"
                >
                  {draftError}
                </p>
              ) : null}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 pt-4">
              {storeId ? (
                <button
                  type="button"
                  onClick={() => {
                    clearStoreId();
                    setDraftId("");
                    setDraftError(null);
                    setModalOpen(false);
                  }}
                  className="min-h-10 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  Disconnect Store
                </button>
              ) : (
                <span />
              )}

              <div className="flex items-center gap-2.5">
                <button
                  type="button"
                  onClick={() => setModalOpen(false)}
                  className="min-h-10 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  className="min-h-10 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-slate-800"
                >
                  Use Custom UUID
                </button>
              </div>
            </div>
          </form>
        </div>
      </ModalDialog>
    </StoreContext.Provider>
  );
}

export function useStoreContext(): StoreContextValue {
  const ctx = useContext(StoreContext);
  if (!ctx) {
    throw new Error("useStoreContext must be used inside StoreProvider.");
  }
  return ctx;
}
