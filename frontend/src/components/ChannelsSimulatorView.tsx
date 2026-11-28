"use client";

import React, {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import Link from "next/link";
import {
  ApiError,
  checkWhatsAppSimulatorStock,
  confirmWhatsAppSimulatorOrder,
  getWhatsAppSimulatorConversation,
  listWhatsAppSimulatorConversations,
  sendWhatsAppSimulatorMessage,
  startWhatsAppSimulatorConversation,
} from "@/lib/api";
import { formatDateTime, formatMoney, shortUuid } from "@/lib/format";
import {
  normalizeBuyerPhone,
  validateCheckoutField,
} from "@/lib/storefrontValidation";
import type {
  SimulatorConversationSummary,
  SimulatorMessage,
  SimulatorProductCard,
} from "@/lib/types";
import {
  AlertTriangleIcon,
  ChannelsIcon,
  PlusIcon,
  RefreshIcon,
} from "./Icons";
import { ModalDialog } from "./ModalDialog";
import { useStoreContext } from "./StoreProvider";
import {
  ErrorAlert,
  LoadingCard,
  OrderStatusBadge,
  PageHeader,
  StockStatusBadge,
  StoreRequiredCard,
} from "./UiPrimitives";

const SAMPLE_PROMPTS = [
  "Show me silver earrings under 500.",
  "Show me all products",
] as const;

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
  return `sim-${Date.now()}`;
}

export function ChannelsSimulatorView() {
  const { storeId, hydrated, demoStore, isDemoStoreActive } = useStoreContext();

  const [conversations, setConversations] = useState<
    SimulatorConversationSummary[]
  >([]);
  const [selectedConversationId, setSelectedConversationId] = useState<
    string | null
  >(null);
  const [activeConversation, setActiveConversation] =
    useState<SimulatorConversationSummary | null>(null);
  const [messages, setMessages] = useState<SimulatorMessage[]>([]);

  const [listResolvedKey, setListResolvedKey] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);
  const [listError, setListError] = useState<string | null>(null);
  const [threadResolvedKey, setThreadResolvedKey] = useState("");
  const [threadError, setThreadError] = useState<string | null>(null);

  // Mobile pane state: show list until user selects or starts a thread
  const [mobileShowChat, setMobileShowChat] = useState(false);

  // Composer state
  const [draft, setDraft] = useState("");
  const [sendingMessage, setSendingMessage] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  // Per-product selected quantities in product cards
  const [qtyDraftByProduct, setQtyDraftByProduct] = useState<
    Record<string, number>
  >({});

  // Per-stock-check message delivery address & stable checkout_token state
  const [addressByMsgId, setAddressByMsgId] = useState<Record<string, string>>(
    {}
  );
  const [confirmingMsgId, setConfirmingMsgId] = useState<string | null>(null);
  const [confirmedMsgIds, setConfirmedMsgIds] = useState<
    Record<string, string>
  >({});
  const checkoutAttemptByMsgRef = useRef<
    Record<string, { signature: string; token: string }>
  >({});

  // New buyer conversation modal
  const [newChatOpen, setNewChatOpen] = useState(false);
  const [buyerName, setBuyerName] = useState("");
  const [buyerPhone, setBuyerPhone] = useState("");
  const [newChatError, setNewChatError] = useState<string | null>(null);
  const [creatingChat, setCreatingChat] = useState(false);

  const formRef = useRef<HTMLFormElement>(null);
  const endOfChatRef = useRef<HTMLDivElement>(null);
  const lastCompositionEndRef = useRef<number | null>(null);

  const inputId = useId();
  const buyerNameId = useId();
  const buyerPhoneId = useId();

  const listQueryKey = storeId ? `${storeId}:${refreshTick}` : "";
  const loadingList = Boolean(
    hydrated && storeId && listResolvedKey !== listQueryKey
  );
  const threadQueryKey =
    storeId && selectedConversationId
      ? `${storeId}:${selectedConversationId}`
      : "";
  const loadingThread = Boolean(
    hydrated && threadQueryKey && threadResolvedKey !== threadQueryKey
  );
  const displayedConversation =
    selectedConversationId && activeConversation?.id === selectedConversationId
      ? activeConversation
      : null;
  const displayedMessages =
    selectedConversationId && activeConversation?.id === selectedConversationId
      ? messages
      : [];
  const displayedThreadError =
    threadQueryKey && threadResolvedKey === threadQueryKey ? threadError : null;

  // Load persisted conversations for the active store
  useEffect(() => {
    if (!hydrated || !storeId) return;
    const controller = new AbortController();
    const activeKey = `${storeId}:${refreshTick}`;

    listWhatsAppSimulatorConversations(storeId, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setListError(null);
        setConversations(res.conversations);
        setListResolvedKey(activeKey);
        setSelectedConversationId((prev) => {
          if (prev && res.conversations.some((c) => c.id === prev)) {
            return prev;
          }
          return res.conversations[0]?.id ?? null;
        });
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setListError(
          err instanceof Error
            ? err.message
            : "Unable to load WhatsApp simulator conversations."
        );
        setListResolvedKey(activeKey);
      });

    return () => {
      controller.abort();
    };
  }, [hydrated, storeId, refreshTick]);

  // Load selected conversation thread from PostgreSQL
  useEffect(() => {
    if (!hydrated || !storeId || !selectedConversationId) {
      return;
    }

    const controller = new AbortController();
    const activeThreadKey = `${storeId}:${selectedConversationId}`;

    getWhatsAppSimulatorConversation(
      storeId,
      selectedConversationId,
      controller.signal
    )
      .then((res) => {
        if (controller.signal.aborted) return;
        setThreadError(null);
        setActiveConversation(res.conversation);
        setMessages(res.messages);
        setThreadResolvedKey(activeThreadKey);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setThreadError(
          err instanceof Error ? err.message : "Unable to load conversation."
        );
        setThreadResolvedKey(activeThreadKey);
      });

    return () => {
      controller.abort();
    };
  }, [hydrated, storeId, selectedConversationId]);

  useEffect(() => {
    endOfChatRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, sendingMessage]);

  const mergeConversationSummary = useCallback(
    (updated: SimulatorConversationSummary) => {
      setActiveConversation(updated);
      setConversations((prev) => {
        const filtered = prev.filter((item) => item.id !== updated.id);
        return [updated, ...filtered];
      });
    },
    []
  );

  const handleStartBuyerChat = async (
    event: React.FormEvent<HTMLFormElement>
  ) => {
    event.preventDefault();
    if (!storeId || creatingChat) return;

    const fakeValues = {
      name: buyerName,
      phone: buyerPhone,
      email: "",
      deliveryAddress: "placeholder",
    };
    const nameErr = validateCheckoutField("name", fakeValues);
    if (nameErr) {
      setNewChatError(nameErr);
      return;
    }
    const phoneErr = validateCheckoutField("phone", fakeValues);
    if (phoneErr) {
      setNewChatError(phoneErr);
      return;
    }

    setCreatingChat(true);
    setNewChatError(null);

    try {
      const created = await startWhatsAppSimulatorConversation({
        store_id: storeId,
        name: buyerName.trim(),
        phone: normalizeBuyerPhone(buyerPhone),
      });
      mergeConversationSummary(created.conversation);
      setSelectedConversationId(created.conversation.id);
      setActiveConversation(created.conversation);
      setMessages(created.messages);
      setThreadError(null);
      setThreadResolvedKey(`${storeId}:${created.conversation.id}`);
      setMobileShowChat(true);
      setBuyerName("");
      setBuyerPhone("");
      setNewChatOpen(false);
      setActionError(null);
    } catch (err) {
      setNewChatError(
        err instanceof Error
          ? err.message
          : "Unable to start buyer conversation."
      );
    } finally {
      setCreatingChat(false);
    }
  };

  const handleSendText = async (rawText: string) => {
    if (!storeId || !selectedConversationId || sendingMessage) return;
    const cleaned = rawText.trim();
    if (!cleaned) return;

    setSendingMessage(true);
    setActionError(null);
    setDraft("");

    try {
      const res = await sendWhatsAppSimulatorMessage(selectedConversationId, {
        store_id: storeId,
        message: cleaned,
      });
      mergeConversationSummary(res.conversation);
      setMessages((prev) => [...prev, ...res.appended_messages]);
    } catch (err) {
      setDraft(cleaned);
      setActionError(
        err instanceof Error ? err.message : "Failed to send buyer message."
      );
    } finally {
      setSendingMessage(false);
    }
  };

  const handleSelectProductAndCheckStock = async (
    product: SimulatorProductCard,
    quantity: number
  ) => {
    if (!storeId || !selectedConversationId || sendingMessage) return;
    const safeQty = Number.isFinite(quantity) && quantity >= 1 ? Math.floor(quantity) : 1;

    setSendingMessage(true);
    setActionError(null);

    try {
      const res = await checkWhatsAppSimulatorStock(selectedConversationId, {
        store_id: storeId,
        product_id: product.product_id,
        quantity: safeQty,
      });
      mergeConversationSummary(res.conversation);
      setMessages((prev) => [...prev, ...res.appended_messages]);
    } catch (err) {
      setActionError(
        err instanceof Error ? err.message : "Failed to check product stock."
      );
    } finally {
      setSendingMessage(false);
    }
  };

  const handleConfirmOrder = async (msg: SimulatorMessage) => {
    if (
      !storeId ||
      !selectedConversationId ||
      confirmingMsgId ||
      sendingMessage
    ) {
      return;
    }

    const p = msg.payload_json;
    if (!p.product_id || !p.quantity) return;

    const rawAddress = (addressByMsgId[msg.id] ?? "").trim();
    if (!rawAddress) {
      setActionError(
        "Please enter a delivery address before confirming the order."
      );
      return;
    }

    const signature = JSON.stringify({
      storeId,
      conversationId: selectedConversationId,
      productId: p.product_id,
      quantity: p.quantity,
      address: rawAddress,
    });

    const existingAttempt = checkoutAttemptByMsgRef.current[msg.id];
    const checkoutToken =
      existingAttempt && existingAttempt.signature === signature
        ? existingAttempt.token
        : generateUuidV4();

    checkoutAttemptByMsgRef.current[msg.id] = {
      signature,
      token: checkoutToken,
    };

    setConfirmingMsgId(msg.id);
    setActionError(null);

    try {
      const res = await confirmWhatsAppSimulatorOrder(selectedConversationId, {
        store_id: storeId,
        checkout_token: checkoutToken,
        product_id: p.product_id,
        quantity: p.quantity,
        delivery_address: rawAddress,
      });
      mergeConversationSummary(res.conversation);
      if (res.appended_messages.length > 0) {
        setMessages((prev) => [...prev, ...res.appended_messages]);
      }
      if (res.order) {
        setConfirmedMsgIds((prev) => ({
          ...prev,
          [msg.id]: res.order!.order_number,
        }));
      }
      delete checkoutAttemptByMsgRef.current[msg.id];
    } catch (err) {
      if (err instanceof ApiError && err.status === 400) {
        // Insufficient stock or inactive product: clear token so next valid attempt gets fresh token.
        delete checkoutAttemptByMsgRef.current[msg.id];
      }
      setActionError(
        err instanceof Error ? err.message : "Failed to confirm order."
      );
    } finally {
      setConfirmingMsgId(null);
    }
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      if (event.nativeEvent.isComposing) return;
      if (
        lastCompositionEndRef.current !== null &&
        Math.abs(event.timeStamp - lastCompositionEndRef.current) < 50
      ) {
        return;
      }
      formRef.current?.requestSubmit();
    }
  };

  if (!hydrated) {
    return (
      <div className="flex flex-col gap-6">
        <PageHeader
          title="Channels · WhatsApp Simulator"
          description="Demo Mode fallback while Meta WhatsApp Cloud API access is restricted."
        />
        <LoadingCard label="Restoring connected store context..." />
      </div>
    );
  }

  if (!storeId) {
    return (
      <div className="flex flex-col gap-6">
        <PageHeader
          title="Channels · WhatsApp Simulator"
          description="Demo Mode fallback while Meta WhatsApp Cloud API access is restricted."
        />
        <StoreRequiredCard sectionName="WhatsApp Simulator" />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="WhatsApp Simulator — Demo Mode"
        description="Interactive fallback simulator for buyer WhatsApp ordering. Connected directly to real PostgreSQL products, inventory, customers, and orders — no real WhatsApp messages are sent."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex min-h-8 items-center gap-1.5 rounded-full bg-amber-50 px-3 py-1 text-xs font-semibold text-amber-900 ring-1 ring-inset ring-amber-600/25">
              <span
                aria-hidden="true"
                className="h-2 w-2 rounded-full bg-amber-500"
              />
              WhatsApp Simulator — Demo Mode
            </span>
            <button
              type="button"
              onClick={() => setRefreshTick((t) => t + 1)}
              className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <RefreshIcon className="h-3.5 w-3.5" />
              Refresh
            </button>
            <button
              type="button"
              onClick={() => {
                setNewChatError(null);
                setNewChatOpen(true);
              }}
              className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white shadow-xs transition-colors hover:bg-emerald-700"
            >
              <PlusIcon className="h-3.5 w-3.5" />
              New Buyer Chat
            </button>
          </div>
        }
      />

      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/80 px-4 py-2.5 text-xs text-amber-950">
        <div className="flex items-start gap-2">
          <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
          <span>
            <strong>Demo Mode Notice:</strong> Meta Business Account is
            permanently restricted, so this simulator runs locally against{" "}
            <span className="font-semibold">
              {demoStore && isDemoStoreActive
                ? demoStore.name
                : `Store ${shortUuid(storeId)}`}
            </span>{" "}
            using real catalog, stock, customer, and checkout tables without
            sending external WhatsApp Cloud API messages.
          </span>
        </div>
        <div className="flex items-center gap-3 text-[11px] font-semibold">
          <Link href="/orders" className="text-amber-900 underline">
            Seller Orders
          </Link>
          <Link href="/inventory" className="text-amber-900 underline">
            Inventory
          </Link>
        </div>
      </div>

      {!isDemoStoreActive && demoStore ? (
        <ErrorAlert
          message={`Connected store (${shortUuid(storeId)}) does not match the configured demo store (${demoStore.name}). Switch to ${demoStore.name} in Store Connection to run simulator flows.`}
        />
      ) : null}

      {listError ? (
        <ErrorAlert
          message={listError}
          onRetry={() => setRefreshTick((t) => t + 1)}
        />
      ) : null}

      <section
        aria-label="WhatsApp Simulator workspace"
        className="grid min-h-[36rem] grid-cols-1 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs lg:grid-cols-[310px_minmax(0,1fr)]"
      >
        {/* Left pane: Conversation list */}
        <aside
          aria-label="Buyer conversations"
          className={`flex flex-col border-b border-slate-200 bg-slate-50/60 lg:border-b-0 lg:border-e ${
            mobileShowChat ? "hidden lg:flex" : "flex"
          }`}
        >
          <div className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-3">
            <div className="flex items-center gap-2">
              <ChannelsIcon className="h-4 w-4 text-emerald-600" />
              <h2 className="text-sm font-semibold text-slate-900">
                Buyer Chats ({conversations.length})
              </h2>
            </div>
            <button
              type="button"
              onClick={() => {
                setNewChatError(null);
                setNewChatOpen(true);
              }}
              className="text-xs font-semibold text-emerald-700 hover:text-emerald-800"
            >
              + New
            </button>
          </div>

          <div className="shop-scroll-region max-h-[34rem] flex-1 divide-y divide-slate-200">
            {loadingList ? (
              <div className="p-4 text-xs text-slate-500">
                Loading conversations...
              </div>
            ) : conversations.length === 0 ? (
              <div className="p-6 text-center">
                <p className="text-xs font-semibold text-slate-800">
                  No simulated WhatsApp chats yet
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  Start a new buyer chat with a name and phone number to test
                  real catalog discovery and checkout.
                </p>
                <button
                  type="button"
                  onClick={() => {
                    setNewChatError(null);
                    setNewChatOpen(true);
                  }}
                  className="mt-3 inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
                >
                  <PlusIcon className="h-3.5 w-3.5" />
                  New Buyer Chat
                </button>
              </div>
            ) : (
              conversations.map((conv) => {
                const isSelected = conv.id === selectedConversationId;
                return (
                  <button
                    key={conv.id}
                    type="button"
                    onClick={() => {
                      setSelectedConversationId(conv.id);
                      setMobileShowChat(true);
                      setActionError(null);
                    }}
                    className={`flex w-full flex-col items-start gap-1 px-4 py-3 text-left transition-colors ${
                      isSelected
                        ? "bg-emerald-50/90 ring-1 ring-inset ring-emerald-500/20"
                        : "hover:bg-white"
                    }`}
                  >
                    <div className="flex w-full items-center justify-between gap-2">
                      <span className="truncate text-sm font-semibold text-slate-900">
                        {conv.customer.name || "WhatsApp Buyer"}
                      </span>
                      <span className="shrink-0 text-[10px] font-medium text-slate-400">
                        {conv.last_message_at
                          ? formatDateTime(conv.last_message_at)
                          : "New"}
                      </span>
                    </div>
                    <span className="font-mono text-[11px] text-slate-500">
                      {conv.customer.phone || "No phone"}
                    </span>
                    {conv.last_message_preview ? (
                      <p className="line-clamp-1 w-full text-xs text-slate-600">
                        {conv.last_message_preview}
                      </p>
                    ) : null}
                  </button>
                );
              })
            )}
          </div>
        </aside>

        {/* Right pane: Active WhatsApp chat */}
        <div
          className={`flex min-h-[34rem] flex-col bg-[#efeae2] ${
            mobileShowChat ? "flex" : "hidden lg:flex"
          }`}
        >
          {!selectedConversationId ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-emerald-600 text-white shadow-xs">
                <ChannelsIcon className="h-6 w-6" />
              </div>
              <h2 className="mt-4 text-base font-semibold text-slate-900">
                WhatsApp Simulator — Demo Mode
              </h2>
              <p className="mt-1.5 max-w-md text-xs leading-relaxed text-slate-700">
                Select an existing conversation on the left or create a new
                simulated buyer chat to test product search, inventory checks,
                and real PostgreSQL order creation.
              </p>
              <button
                type="button"
                onClick={() => {
                  setNewChatError(null);
                  setNewChatOpen(true);
                }}
                className="mt-4 inline-flex min-h-10 items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-700"
              >
                <PlusIcon className="h-4 w-4" />
                Start New Buyer Chat
              </button>
            </div>
          ) : !displayedConversation ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              {displayedThreadError ? (
                <div className="w-full max-w-md">
                  <ErrorAlert message={displayedThreadError} />
                </div>
              ) : (
                <p className="text-xs font-medium text-slate-700">
                  Loading WhatsApp conversation...
                </p>
              )}
            </div>
          ) : (
            <>
              {/* Active chat header */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-white px-4 py-3">
                <div className="flex min-w-0 items-center gap-3">
                  <button
                    type="button"
                    onClick={() => setMobileShowChat(false)}
                    className="inline-flex min-h-8 items-center rounded-md border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 lg:hidden"
                  >
                    ← Chats
                  </button>
                  <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-emerald-600 text-xs font-bold text-white">
                    {(displayedConversation.customer.name || "WB")
                      .slice(0, 2)
                      .toUpperCase()}
                  </div>
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-slate-900">
                      {displayedConversation.customer.name || "WhatsApp Buyer"}
                    </p>
                    <p className="truncate font-mono text-[11px] text-slate-500">
                      {displayedConversation.customer.phone} · WhatsApp Simulator
                      (Demo Mode)
                    </p>
                  </div>
                </div>

                <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-[11px] font-semibold text-emerald-700 ring-1 ring-inset ring-emerald-600/20">
                  {displayedConversation.status}
                </span>
              </div>

              {displayedThreadError ? (
                <div className="p-4">
                  <ErrorAlert message={displayedThreadError} />
                </div>
              ) : null}

              {/* Scrollable chat bubbles */}
              <div className="shop-scroll-region max-h-[28rem] flex-1 space-y-3 px-4 py-4 sm:px-6">
                {loadingThread && displayedMessages.length === 0 ? (
                  <p className="text-center text-xs text-slate-600">
                    Loading conversation history...
                  </p>
                ) : (
                  displayedMessages.map((msg) => {
                    const isBuyer = msg.direction === "inbound";
                    const payload = msg.payload_json || {};
                    const products = payload.products ?? [];
                    const isStockCheck = payload.action === "stock_check";
                    const isOrderConfirmed =
                      payload.action === "order_confirmed" && payload.order;
                    const confirmedOrderNo = confirmedMsgIds[msg.id];

                    return (
                      <div
                        key={msg.id}
                        className={`flex flex-col ${
                          isBuyer ? "items-end" : "items-start"
                        }`}
                      >
                        <div
                          className={`max-w-[92%] rounded-2xl px-4 py-2.5 text-sm shadow-xs sm:max-w-[80%] ${
                            isBuyer
                              ? "rounded-tr-sm bg-[#d9fdd3] text-slate-900"
                              : "rounded-tl-sm border border-slate-200/80 bg-white text-slate-900"
                          }`}
                        >
                          <div className="mb-1 flex items-center justify-between gap-3 text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                            <span>
                              {isBuyer
                                ? displayedConversation.customer.name || "Buyer"
                                : payload.assistant_mode === "tool_fallback"
                                  ? "KartAI · Live Catalogue"
                                  : "KartAI Assistant"}
                            </span>
                            <span className="font-normal">
                              {formatDateTime(msg.sent_at)}
                            </span>
                          </div>

                          {msg.body ? (
                            <p className="whitespace-pre-wrap break-words text-[13px] leading-relaxed text-slate-900">
                              {msg.body}
                            </p>
                          ) : null}

                          {/* Interactive Product Cards returned from real DB search_products */}
                          {!isBuyer && products.length > 0 ? (
                            <ul role="list" className="mt-3 space-y-2.5">
                              {products.map((product) => {
                                const selectedQty =
                                  qtyDraftByProduct[product.product_id] ?? 1;
                                const canSelect =
                                  product.available_quantity !== null &&
                                  product.available_quantity > 0;

                                return (
                                  <li
                                    key={product.product_id}
                                    className="rounded-xl border border-slate-200 bg-slate-50/90 p-3"
                                  >
                                    <div className="flex flex-wrap items-start justify-between gap-2">
                                      <div className="min-w-0">
                                        <p className="text-xs font-semibold text-slate-900">
                                          {product.name}
                                        </p>
                                        <p className="mt-0.5 text-[11px] text-slate-500">
                                          {product.category
                                            ? `${product.category} · `
                                            : ""}
                                          SKU:{" "}
                                          <span className="font-mono">
                                            {product.sku}
                                          </span>
                                        </p>
                                      </div>
                                      <p className="text-xs font-bold tabular-nums text-slate-900">
                                        {formatMoney(
                                          product.price,
                                          product.currency
                                        )}{" "}
                                        <span className="font-mono text-[10px] font-normal text-slate-500">
                                          {product.currency}
                                        </span>
                                      </p>
                                    </div>

                                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                                      <div className="flex items-center gap-2">
                                        {product.stock_status === "untracked" ? (
                                          <span className="rounded-full bg-slate-200 px-2 py-0.5 text-[10px] font-medium text-slate-700">
                                            Untracked
                                          </span>
                                        ) : (
                                          <StockStatusBadge
                                            status={product.stock_status}
                                          />
                                        )}
                                        <span className="text-[11px] text-slate-600 tabular-nums">
                                          {product.available_quantity !== null
                                            ? `${product.available_quantity} in stock`
                                            : "No stock record"}
                                        </span>
                                      </div>

                                      <div className="flex items-center gap-1.5">
                                        <label
                                          htmlFor={`qty-${msg.id}-${product.product_id}`}
                                          className="text-[11px] font-medium text-slate-600"
                                        >
                                          Qty
                                        </label>
                                        <input
                                          id={`qty-${msg.id}-${product.product_id}`}
                                          type="number"
                                          min={1}
                                          max={1000}
                                          value={selectedQty}
                                          onChange={(e) => {
                                            const parsed = Number.parseInt(
                                              e.target.value,
                                              10
                                            );
                                            setQtyDraftByProduct((prev) => ({
                                              ...prev,
                                              [product.product_id]:
                                                Number.isFinite(parsed) &&
                                                parsed >= 1
                                                  ? parsed
                                                  : 1,
                                            }));
                                          }}
                                          className="h-7 w-14 rounded-md border border-slate-300 bg-white px-2 text-xs text-slate-900 tabular-nums"
                                        />
                                        <button
                                          type="button"
                                          disabled={sendingMessage}
                                          onClick={() =>
                                            void handleSelectProductAndCheckStock(
                                              product,
                                              selectedQty
                                            )
                                          }
                                          className={`inline-flex h-7 items-center rounded-md px-2.5 text-[11px] font-semibold transition-colors ${
                                            canSelect
                                              ? "bg-emerald-600 text-white hover:bg-emerald-700"
                                              : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
                                          } disabled:opacity-50`}
                                        >
                                          Select &amp; Check Stock
                                        </button>
                                      </div>
                                    </div>
                                  </li>
                                );
                              })}
                            </ul>
                          ) : null}

                          {/* Inline Order Confirmation Card after Stock Check passes */}
                          {!isBuyer && isStockCheck && payload.can_order ? (
                            <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50/60 p-3">
                              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                                <span className="font-semibold text-slate-900">
                                  {payload.product_name} × {payload.quantity}
                                </span>
                                <span className="font-bold text-slate-900 tabular-nums">
                                  {formatMoney(
                                    Number(payload.unit_price || 0) *
                                      Number(payload.quantity || 1),
                                    payload.currency || "INR"
                                  )}
                                </span>
                              </div>

                              {confirmedOrderNo ? (
                                <p className="mt-2 text-xs font-semibold text-emerald-700">
                                  Confirmed as {confirmedOrderNo}
                                </p>
                              ) : (
                                <div className="mt-2.5 space-y-2">
                                  <label
                                    htmlFor={`addr-${msg.id}`}
                                    className="block text-[11px] font-medium text-slate-700"
                                  >
                                    Delivery address
                                  </label>
                                  <textarea
                                    id={`addr-${msg.id}`}
                                    rows={2}
                                    value={addressByMsgId[msg.id] ?? ""}
                                    onChange={(e) =>
                                      setAddressByMsgId((prev) => ({
                                        ...prev,
                                        [msg.id]: e.target.value,
                                      }))
                                    }
                                    placeholder="42 MG Road, Bengaluru 560001"
                                    className="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-emerald-600"
                                  />
                                  <button
                                    type="button"
                                    disabled={confirmingMsgId === msg.id}
                                    onClick={() => void handleConfirmOrder(msg)}
                                    className="inline-flex min-h-8 w-full items-center justify-center rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-emerald-700 disabled:opacity-50"
                                  >
                                    {confirmingMsgId === msg.id
                                      ? "Placing Order..."
                                      : "Confirm Order"}
                                  </button>
                                </div>
                              )}
                            </div>
                          ) : null}

                          {/* Persisted Order Confirmation Card */}
                          {!isBuyer && isOrderConfirmed && payload.order ? (
                            <div className="mt-3 rounded-xl border border-emerald-200 bg-emerald-50 p-3">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-mono text-xs font-bold text-slate-900">
                                  {payload.order.order_number}
                                </span>
                                <OrderStatusBadge status={payload.order.status} />
                              </div>
                              <p className="mt-1.5 text-xs font-semibold text-slate-900">
                                Total:{" "}
                                {formatMoney(
                                  payload.order.total_amount,
                                  payload.order.currency
                                )}{" "}
                                ({payload.order.currency})
                              </p>
                              <div className="mt-2.5 flex flex-wrap gap-3 text-[11px] font-semibold text-emerald-800">
                                <Link href="/orders" className="underline">
                                  View in Seller Orders →
                                </Link>
                                <Link href="/inventory" className="underline">
                                  Check Updated Inventory →
                                </Link>
                              </div>
                            </div>
                          ) : null}
                        </div>
                      </div>
                    );
                  })
                )}

                {sendingMessage ? (
                  <div className="flex items-start">
                    <div className="rounded-2xl rounded-tl-sm border border-slate-200 bg-white px-4 py-2.5 text-xs text-slate-600 shadow-xs">
                      Processing buyer message...
                    </div>
                  </div>
                ) : null}

                <div ref={endOfChatRef} />
              </div>

              {actionError ? (
                <div className="border-t border-red-200 bg-red-50 px-4 py-2 text-xs font-medium text-red-800">
                  {actionError}
                </div>
              ) : null}

              {/* Quick sample prompts */}
              <div className="flex flex-wrap items-center gap-1.5 border-t border-slate-200/80 bg-[#f7f5f0] px-4 py-2">
                <span className="text-[11px] font-medium text-slate-500">
                  Try:
                </span>
                {SAMPLE_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    disabled={sendingMessage}
                    onClick={() => void handleSendText(prompt)}
                    className="inline-flex min-h-7 items-center rounded-full border border-slate-300 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-700 hover:border-emerald-500 hover:text-emerald-700 disabled:opacity-45"
                  >
                    {prompt}
                  </button>
                ))}
              </div>

              {/* Message composer */}
              <form
                ref={formRef}
                onSubmit={(event) => {
                  event.preventDefault();
                  void handleSendText(draft);
                }}
                className="border-t border-slate-200 bg-white p-3 sm:px-4"
              >
                <label htmlFor={inputId} className="visually-hidden">
                  Simulated WhatsApp buyer message
                </label>
                <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
                  <textarea
                    id={inputId}
                    rows={2}
                    maxLength={4000}
                    disabled={sendingMessage}
                    value={draft}
                    onChange={(event) => setDraft(event.target.value)}
                    onCompositionEnd={(event) => {
                      lastCompositionEndRef.current = event.timeStamp;
                    }}
                    onKeyDown={handleKeyDown}
                    placeholder='Type a buyer WhatsApp message (e.g. "Show me silver earrings under 500.")...'
                    className="block min-h-[2.75rem] w-full flex-1 resize-y rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-emerald-600 disabled:bg-slate-50"
                  />
                  <button
                    type="submit"
                    disabled={sendingMessage || !draft.trim()}
                    className="inline-flex min-h-10 shrink-0 items-center justify-center rounded-xl bg-emerald-600 px-5 py-2 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:text-slate-600"
                  >
                    {sendingMessage ? "Sending..." : "Send"}
                  </button>
                </div>
              </form>
            </>
          )}
        </div>
      </section>

      <ModalDialog
        open={newChatOpen}
        onClose={() => setNewChatOpen(false)}
        title="Start Simulated Buyer Chat"
        subtitle="Reuses existing store customer records when the normalized phone number matches."
      >
        <form onSubmit={handleStartBuyerChat} className="space-y-4" noValidate>
          {newChatError ? (
            <p
              role="alert"
              className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs font-medium text-red-800"
            >
              {newChatError}
            </p>
          ) : null}

          <div>
            <label
              htmlFor={buyerNameId}
              className="block text-sm font-medium text-slate-800"
            >
              Buyer full name{" "}
              <span aria-hidden="true" className="text-red-600">
                *
              </span>
            </label>
            <input
              id={buyerNameId}
              type="text"
              required
              autoFocus
              value={buyerName}
              onChange={(event) => setBuyerName(event.target.value)}
              placeholder="Ananya Rao"
              className="mt-1.5 min-h-11 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-emerald-600"
            />
          </div>

          <div>
            <label
              htmlFor={buyerPhoneId}
              className="block text-sm font-medium text-slate-800"
            >
              Buyer WhatsApp phone{" "}
              <span aria-hidden="true" className="text-red-600">
                *
              </span>
            </label>
            <input
              id={buyerPhoneId}
              type="tel"
              required
              value={buyerPhone}
              onChange={(event) => setBuyerPhone(event.target.value)}
              placeholder="+91 9876543210"
              className="mt-1.5 min-h-11 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-emerald-600"
            />
          </div>

          <div className="flex justify-end gap-2.5 border-t border-slate-200 pt-4">
            <button
              type="button"
              onClick={() => setNewChatOpen(false)}
              className="min-h-10 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={creatingChat}
              className="min-h-10 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
            >
              {creatingChat ? "Starting..." : "Start Buyer Chat"}
            </button>
          </div>
        </form>
      </ModalDialog>
    </div>
  );
}
