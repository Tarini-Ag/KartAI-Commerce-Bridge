"use client";

import React, {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  ApiError,
  checkInstagramSimulatorStock,
  confirmInstagramSimulatorOrder,
  getInstagramSimulatorConversation,
  listInstagramSimulatorConversations,
  sendInstagramSimulatorMessage,
  startInstagramSimulatorConversation,
} from "@/lib/api";
import {
  formatDateTime,
  formatMoney,
  formatShortDate,
  shortUuid,
} from "@/lib/format";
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
  InstagramIcon,
  MinusIcon,
  PlusIcon,
  RefreshIcon,
  SearchIcon,
} from "./Icons";
import { ModalDialog } from "./ModalDialog";
import { useStoreContext } from "./StoreProvider";
import { getPlaceholderVisual } from "./storefront/placeholderTheme";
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
  "Where is my order?",
  "What is my order status?",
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
  return `ig-sim-${Date.now()}`;
}

function getInitials(label: string | null | undefined): string {
  const cleaned = (label || "IG").replace(/^@/, "").trim();
  const parts = cleaned.split(/[\s._-]+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return cleaned.slice(0, 2).toUpperCase() || "IG";
}

function formatHandle(handle: string | null | undefined): string {
  if (!handle) return "@buyer";
  return handle.startsWith("@") ? handle : `@${handle}`;
}

export function InstagramSimulatorView() {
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
  const [inboxSearch, setInboxSearch] = useState("");
  const [readTimestampByConv, setReadTimestampByConv] = useState<
    Record<string, number>
  >({});

  const [listResolvedKey, setListResolvedKey] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);
  const [listError, setListError] = useState<string | null>(null);
  const [threadResolvedKey, setThreadResolvedKey] = useState("");
  const [threadError, setThreadError] = useState<string | null>(null);

  const [mobileShowChat, setMobileShowChat] = useState(false);

  const [draft, setDraft] = useState("");
  const [sendingMessage, setSendingMessage] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const [qtyDraftByProduct, setQtyDraftByProduct] = useState<
    Record<string, number>
  >({});
  const [addressByMsgId, setAddressByMsgId] = useState<Record<string, string>>(
    {}
  );
  const [phoneByMsgId, setPhoneByMsgId] = useState<Record<string, string>>({});
  const [confirmingMsgId, setConfirmingMsgId] = useState<string | null>(null);
  const [confirmedMsgIds, setConfirmedMsgIds] = useState<
    Record<string, string>
  >({});
  const checkoutAttemptByMsgRef = useRef<
    Record<string, { signature: string; token: string }>
  >({});

  // New Instagram DM modal
  const [newChatOpen, setNewChatOpen] = useState(false);
  const [igHandle, setIgHandle] = useState("");
  const [buyerName, setBuyerName] = useState("");
  const [buyerPhone, setBuyerPhone] = useState("");
  const [newChatError, setNewChatError] = useState<string | null>(null);
  const [creatingChat, setCreatingChat] = useState(false);

  const formRef = useRef<HTMLFormElement>(null);
  const endOfChatRef = useRef<HTMLDivElement>(null);
  const lastCompositionEndRef = useRef<number | null>(null);

  const inputId = useId();
  const inboxSearchId = useId();
  const igHandleId = useId();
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

  const markConversationRead = useCallback(
    (convId: string, timestampIso?: string | null) => {
      const msgTime = timestampIso ? Date.parse(timestampIso) : Date.now();
      const targetMs = Number.isFinite(msgTime) ? msgTime : Date.now();
      setReadTimestampByConv((prev) => ({
        ...prev,
        [convId]: Math.max(prev[convId] ?? 0, targetMs, Date.now()),
      }));
    },
    []
  );

  // Load persisted Instagram DM conversations
  useEffect(() => {
    if (!hydrated || !storeId) return;
    const controller = new AbortController();
    const activeKey = `${storeId}:${refreshTick}`;

    listInstagramSimulatorConversations(storeId, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setListError(null);
        setConversations(res.conversations);
        setListResolvedKey(activeKey);
        setSelectedConversationId((prev) => {
          if (prev && res.conversations.some((c) => c.id === prev)) {
            return prev;
          }
          const first = res.conversations[0];
          if (first) {
            markConversationRead(first.id, first.last_message_at);
            return first.id;
          }
          return null;
        });
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setListError(
          err instanceof Error
            ? err.message
            : "Unable to load Instagram DM conversations."
        );
        setListResolvedKey(activeKey);
      });

    return () => {
      controller.abort();
    };
  }, [hydrated, storeId, refreshTick, markConversationRead]);

  // Load selected Instagram DM thread
  useEffect(() => {
    if (!hydrated || !storeId || !selectedConversationId) return;

    const controller = new AbortController();
    const activeThreadKey = `${storeId}:${selectedConversationId}`;

    getInstagramSimulatorConversation(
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
        markConversationRead(
          res.conversation.id,
          res.conversation.last_message_at
        );
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setThreadError(
          err instanceof Error
            ? err.message
            : "Unable to load Instagram DM thread."
        );
        setThreadResolvedKey(activeThreadKey);
      });

    return () => {
      controller.abort();
    };
  }, [hydrated, storeId, selectedConversationId, markConversationRead]);

  useEffect(() => {
    endOfChatRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, sendingMessage]);

  const filteredConversations = useMemo(() => {
    const q = inboxSearch.trim().toLowerCase();
    if (!q) return conversations;
    return conversations.filter((conv) => {
      const hay = [
        conv.customer.name ?? "",
        conv.customer.instagram_id ?? "",
        conv.customer.phone ?? "",
        conv.last_message_preview ?? "",
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [conversations, inboxSearch]);

  const mergeConversationSummary = useCallback(
    (updated: SimulatorConversationSummary) => {
      setActiveConversation(updated);
      markConversationRead(updated.id, updated.last_message_at);
      setConversations((prev) => {
        const filtered = prev.filter((item) => item.id !== updated.id);
        return [updated, ...filtered];
      });
    },
    [markConversationRead]
  );

  const handleStartInstagramDm = async (
    event: React.FormEvent<HTMLFormElement>
  ) => {
    event.preventDefault();
    if (!storeId || creatingChat) return;

    const cleanHandle = igHandle.trim().replace(/^@+/, "");
    if (!cleanHandle) {
      setNewChatError("Instagram handle is required (e.g. @ananya.style).");
      return;
    }
    if (!/^[A-Za-z0-9._]{1,64}$/.test(cleanHandle) || cleanHandle.includes("..")) {
      setNewChatError(
        "Handle may contain letters, numbers, periods, and underscores only."
      );
      return;
    }

    let normalizedPhone: string | null = null;
    if (buyerPhone.trim()) {
      const phoneErr = validateCheckoutField("phone", {
        name: "placeholder",
        phone: buyerPhone,
        email: "",
        deliveryAddress: "placeholder",
      });
      if (phoneErr) {
        setNewChatError(phoneErr);
        return;
      }
      normalizedPhone = normalizeBuyerPhone(buyerPhone);
    }

    setCreatingChat(true);
    setNewChatError(null);

    try {
      const created = await startInstagramSimulatorConversation({
        store_id: storeId,
        instagram_handle: cleanHandle,
        name: buyerName.trim() || null,
        phone: normalizedPhone,
      });
      mergeConversationSummary(created.conversation);
      setSelectedConversationId(created.conversation.id);
      setActiveConversation(created.conversation);
      setMessages(created.messages);
      setThreadError(null);
      setThreadResolvedKey(`${storeId}:${created.conversation.id}`);
      setMobileShowChat(true);
      setIgHandle("");
      setBuyerName("");
      setBuyerPhone("");
      setNewChatOpen(false);
      setActionError(null);
    } catch (err) {
      setNewChatError(
        err instanceof Error
          ? err.message
          : "Unable to start Instagram DM conversation."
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
      const res = await sendInstagramSimulatorMessage(selectedConversationId, {
        store_id: storeId,
        message: cleaned,
      });
      mergeConversationSummary(res.conversation);
      setMessages((prev) => [...prev, ...res.appended_messages]);
    } catch (err) {
      setDraft(cleaned);
      setActionError(
        err instanceof Error ? err.message : "Failed to send message."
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
    const safeQty =
      Number.isFinite(quantity) && quantity >= 1 ? Math.floor(quantity) : 1;

    setSendingMessage(true);
    setActionError(null);

    try {
      const res = await checkInstagramSimulatorStock(selectedConversationId, {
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
        "Please enter your delivery address before confirming the order."
      );
      return;
    }

    const existingPhone = displayedConversation?.customer.phone ?? null;
    let contactPhone: string | null = null;
    if (!existingPhone) {
      const rawPhone = (phoneByMsgId[msg.id] ?? "").trim();
      const phoneErr = validateCheckoutField("phone", {
        name: "placeholder",
        phone: rawPhone,
        email: "",
        deliveryAddress: rawAddress,
      });
      if (phoneErr) {
        setActionError(phoneErr);
        return;
      }
      contactPhone = normalizeBuyerPhone(rawPhone);
    }

    const signature = JSON.stringify({
      storeId,
      conversationId: selectedConversationId,
      productId: p.product_id,
      quantity: p.quantity,
      address: rawAddress,
      phone: contactPhone ?? existingPhone ?? "",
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
      const res = await confirmInstagramSimulatorOrder(selectedConversationId, {
        store_id: storeId,
        checkout_token: checkoutToken,
        product_id: p.product_id,
        quantity: p.quantity,
        delivery_address: rawAddress,
        phone: contactPhone,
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
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        delete checkoutAttemptByMsgRef.current[msg.id];
      }
      setActionError(
        err instanceof Error ? err.message : "Could not place the order."
      );
    } finally {
      setConfirmingMsgId(null);
    }
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.nativeEvent.isComposing
    ) {
      if (
        lastCompositionEndRef.current !== null &&
        event.timeStamp - lastCompositionEndRef.current < 32
      ) {
        return;
      }
      event.preventDefault();
      if (!sendingMessage && draft.trim()) {
        formRef.current?.requestSubmit();
      }
    }
  };

  if (!hydrated) {
    return <LoadingCard label="Loading Instagram DM simulator..." />;
  }

  if (!storeId) {
    return <StoreRequiredCard sectionName="Instagram DM Simulator" />;
  }

  const storeHandle = demoStore?.slug
    ? `@${demoStore.slug.replace(/-/g, "_")}`
    : "@kartai_store";

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Instagram DM"
        description="Simulated Instagram Direct Messages shopping experience connected to live store products, inventory, and orders."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-gradient-to-r from-amber-500/15 via-pink-500/15 to-purple-600/15 px-3 py-1 text-xs font-semibold text-pink-800 ring-1 ring-inset ring-pink-500/25">
              <span
                aria-hidden="true"
                className="h-2 w-2 rounded-full bg-gradient-to-tr from-[#F58529] via-[#DD2A7B] to-[#8134AF]"
              />
              Instagram DM — Demo Mode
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
              className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-gradient-to-r from-[#F58529] via-[#DD2A7B] to-[#8134AF] px-3.5 py-1.5 text-xs font-semibold text-white shadow-xs transition-opacity hover:opacity-95"
            >
              <PlusIcon className="h-3.5 w-3.5" />
              New Instagram DM
            </button>
          </div>
        }
      />

      <div className="flex items-start gap-2 rounded-xl border border-pink-200/80 bg-gradient-to-r from-amber-50/70 via-pink-50/60 to-purple-50/70 px-4 py-2.5 text-xs text-slate-700">
        <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0 text-pink-600" />
        <span>
          <strong>Demo Mode Notice:</strong> This Instagram DM workspace runs
          locally against{" "}
          <span className="font-semibold text-slate-900">
            {demoStore && isDemoStoreActive
              ? demoStore.name
              : `Store ${shortUuid(storeId)}`}
          </span>{" "}
          using live catalog, stock, customer, and order records without sending
          external Instagram Graph API messages.
        </span>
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
        aria-label="Instagram Direct Messages workspace"
        className="grid min-h-[38rem] grid-cols-1 overflow-hidden rounded-2xl border border-[#dbdbdb] bg-white shadow-xs lg:grid-cols-[330px_minmax(0,1fr)]"
      >
        {/* Left panel: Instagram DM inbox */}
        <aside
          aria-label="Instagram DM inbox"
          className={`flex flex-col border-b border-[#dbdbdb] bg-white lg:border-b-0 lg:border-e ${
            mobileShowChat ? "hidden lg:flex" : "flex"
          }`}
        >
          <div className="flex items-center justify-between border-b border-[#efefef] px-4 py-3.5">
            <div className="flex min-w-0 items-center gap-2.5">
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-gradient-to-tr from-[#F58529] via-[#DD2A7B] to-[#8134AF] text-white shadow-xs">
                <InstagramIcon className="h-4 w-4" />
              </span>
              <div className="min-w-0">
                <h2 className="truncate text-sm font-bold tracking-tight text-slate-900">
                  {storeHandle}
                </h2>
                <p className="text-[11px] font-medium text-slate-500">
                  Messages ({conversations.length})
                </p>
              </div>
            </div>
            <button
              type="button"
              onClick={() => {
                setNewChatError(null);
                setNewChatOpen(true);
              }}
              aria-label="New Instagram message"
              className="inline-flex h-8 items-center gap-1 rounded-lg px-2 text-xs font-semibold text-[#0095f6] hover:bg-sky-50"
            >
              <PlusIcon className="h-4 w-4" />
              New
            </button>
          </div>

          <div className="border-b border-[#efefef] px-3 py-2.5">
            <label htmlFor={inboxSearchId} className="visually-hidden">
              Search Instagram conversations
            </label>
            <div className="relative">
              <SearchIcon className="pointer-events-none absolute top-1/2 left-3 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
              <input
                id={inboxSearchId}
                type="search"
                value={inboxSearch}
                onChange={(e) => setInboxSearch(e.target.value)}
                placeholder="Search handles or messages"
                className="h-9 w-full rounded-xl bg-[#efefef] pr-3 pl-8.5 text-xs text-slate-900 placeholder:text-slate-500 focus:bg-white focus:ring-1 focus:ring-slate-300 focus:outline-none"
              />
            </div>
          </div>

          <div className="shop-scroll-region flex-1 divide-y divide-[#f5f5f5]">
            {loadingList ? (
              <div className="p-4 text-xs text-slate-500">
                Loading Instagram DMs...
              </div>
            ) : filteredConversations.length === 0 ? (
              <div className="p-6 text-center">
                <p className="text-xs font-semibold text-slate-800">
                  {conversations.length === 0
                    ? "No Instagram DMs yet"
                    : "No matching conversations"}
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {conversations.length === 0
                    ? "Start a simulated Instagram DM thread to browse products and place orders."
                    : "Try a different handle, name, or keyword."}
                </p>
                {conversations.length === 0 ? (
                  <button
                    type="button"
                    onClick={() => {
                      setNewChatError(null);
                      setNewChatOpen(true);
                    }}
                    className="mt-3 inline-flex min-h-8 items-center rounded-lg bg-[#0095f6] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#1877f2]"
                  >
                    New Instagram DM
                  </button>
                ) : null}
              </div>
            ) : (
              filteredConversations.map((conv) => {
                const isSelected = conv.id === selectedConversationId;
                const lastMsgMs = conv.last_message_at
                  ? Date.parse(conv.last_message_at)
                  : 0;
                const readMs = readTimestampByConv[conv.id] ?? 0;
                const hasUnread = Boolean(
                  !isSelected && lastMsgMs > 0 && lastMsgMs > readMs
                );
                const handle = formatHandle(conv.customer.instagram_id);
                const displayName = conv.customer.name || handle;

                return (
                  <button
                    key={conv.id}
                    type="button"
                    onClick={() => {
                      setSelectedConversationId(conv.id);
                      markConversationRead(conv.id, conv.last_message_at);
                      setMobileShowChat(true);
                      setActionError(null);
                    }}
                    className={`flex w-full items-center gap-3 px-4 py-3 text-left transition-colors ${
                      isSelected ? "bg-[#efefef]" : "bg-white hover:bg-[#fafafa]"
                    }`}
                  >
                    <span
                      aria-hidden="true"
                      className={`shrink-0 rounded-full p-[2px] ${
                        isSelected || hasUnread
                          ? "bg-gradient-to-tr from-[#F58529] via-[#DD2A7B] to-[#8134AF]"
                          : "bg-slate-200"
                      }`}
                    >
                      <span className="flex h-10 w-10 items-center justify-center rounded-full border-2 border-white bg-slate-100 text-xs font-bold text-slate-800">
                        {getInitials(conv.customer.name || conv.customer.instagram_id)}
                      </span>
                    </span>

                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <span
                          className={`truncate text-xs ${
                            hasUnread
                              ? "font-bold text-slate-950"
                              : "font-semibold text-slate-900"
                          }`}
                        >
                          {displayName}
                        </span>
                        <span className="shrink-0 text-[10px] text-slate-400">
                          {conv.last_message_at
                            ? formatShortDate(conv.last_message_at)
                            : ""}
                        </span>
                      </div>
                      <p className="truncate text-[11px] font-medium text-slate-500">
                        {handle}
                      </p>
                      <div className="mt-0.5 flex items-center justify-between gap-2">
                        <p
                          className={`truncate text-xs ${
                            hasUnread
                              ? "font-semibold text-slate-900"
                              : "text-slate-500"
                          }`}
                        >
                          {conv.last_message_preview || "Tap to open DM"}
                        </p>
                        {hasUnread ? (
                          <span
                            aria-label="Unread messages"
                            className="h-2 w-2 shrink-0 rounded-full bg-[#0095f6]"
                          />
                        ) : null}
                      </div>
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </aside>

        {/* Right panel: Active Instagram DM conversation */}
        <div
          className={`flex flex-col bg-white ${
            mobileShowChat ? "flex" : "hidden lg:flex"
          }`}
        >
          {!selectedConversationId ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              <div className="flex h-16 w-16 items-center justify-center rounded-full border-2 border-slate-900 text-slate-900">
                <InstagramIcon className="h-7 w-7" />
              </div>
              <h3 className="mt-4 text-base font-semibold text-slate-900">
                Your Instagram Messages
              </h3>
              <p className="mt-1 max-w-sm text-xs text-slate-500">
                Start a buyer DM thread to discover products, check live
                stock, confirm orders, and track order status.
              </p>
              <button
                type="button"
                onClick={() => {
                  setNewChatError(null);
                  setNewChatOpen(true);
                }}
                className="mt-4 inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-[#0095f6] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1877f2]"
              >
                Send Message
              </button>
            </div>
          ) : !displayedConversation ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              {displayedThreadError ? (
                <div className="w-full max-w-md">
                  <ErrorAlert message={displayedThreadError} />
                </div>
              ) : (
                <p className="text-xs font-medium text-slate-600">
                  Loading Instagram DM conversation...
                </p>
              )}
            </div>
          ) : (
            <>
              {/* Active Instagram DM header */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#efefef] bg-white px-4 py-3">
                <div className="flex min-w-0 items-center gap-3">
                  <button
                    type="button"
                    onClick={() => setMobileShowChat(false)}
                    className="inline-flex min-h-8 items-center rounded-lg border border-slate-200 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50 lg:hidden"
                  >
                    ← Inbox
                  </button>
                  <span
                    aria-hidden="true"
                    className="shrink-0 rounded-full bg-gradient-to-tr from-[#F58529] via-[#DD2A7B] to-[#8134AF] p-[2px]"
                  >
                    <span className="flex h-9 w-9 items-center justify-center rounded-full border-2 border-white bg-slate-100 text-xs font-bold text-slate-800">
                      {getInitials(
                        displayedConversation.customer.name ||
                          displayedConversation.customer.instagram_id
                      )}
                    </span>
                  </span>
                  <div className="min-w-0">
                    <p className="truncate text-sm font-semibold text-slate-900">
                      {displayedConversation.customer.name ||
                        formatHandle(
                          displayedConversation.customer.instagram_id
                        )}
                    </p>
                    <p className="truncate text-[11px] text-slate-500">
                      {formatHandle(displayedConversation.customer.instagram_id)}
                      {displayedConversation.customer.phone
                        ? ` · ${displayedConversation.customer.phone}`
                        : ""}
                    </p>
                  </div>
                </div>

                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[11px] font-medium text-slate-600">
                  Instagram DM
                </span>
              </div>

              {displayedThreadError ? (
                <div className="p-4">
                  <ErrorAlert message={displayedThreadError} />
                </div>
              ) : null}

              {/* Scrollable DM stream */}
              <div className="shop-scroll-region max-h-[30rem] flex-1 space-y-3 bg-white px-4 py-4 sm:px-6">
                {loadingThread && displayedMessages.length === 0 ? (
                  <p className="text-center text-xs text-slate-500">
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
                    const needsPhoneInput =
                      !displayedConversation.customer.phone;

                    return (
                      <div
                        key={msg.id}
                        className={`flex flex-col ${
                          isBuyer ? "items-end" : "items-start"
                        }`}
                      >
                        <div
                          className={`flex max-w-[92%] items-end gap-2 sm:max-w-[82%] ${
                            isBuyer ? "flex-row-reverse" : "flex-row"
                          }`}
                        >
                          {!isBuyer ? (
                            <span
                              aria-hidden="true"
                              className="mb-1 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-gradient-to-tr from-[#F58529] via-[#DD2A7B] to-[#8134AF] text-[10px] font-bold text-white"
                            >
                              KA
                            </span>
                          ) : null}

                          <div
                            className={`rounded-2xl px-4 py-2.5 text-sm ${
                              isBuyer
                                ? "rounded-br-sm bg-gradient-to-r from-[#3797F0] to-[#5851DB] text-white shadow-xs"
                                : "rounded-bl-sm bg-[#efefef] text-slate-900"
                            }`}
                          >
                            {msg.body ? (
                              <p
                                className={`whitespace-pre-wrap break-words text-[13px] leading-relaxed ${
                                  isBuyer ? "text-white" : "text-slate-900"
                                }`}
                              >
                                {msg.body}
                              </p>
                            ) : null}

                            {/* Instagram shopping product recommendation cards */}
                            {!isBuyer && products.length > 0 ? (
                              <ul role="list" className="mt-3 space-y-2.5">
                                {products.map((product) => {
                                  const selectedQty =
                                    qtyDraftByProduct[product.product_id] ?? 1;
                                  const canSelect =
                                    product.available_quantity !== null &&
                                    product.available_quantity > 0;
                                  const visual = getPlaceholderVisual(
                                    product.category,
                                    product.name
                                  );

                                  return (
                                    <li
                                      key={product.product_id}
                                      className="rounded-2xl border border-[#dbdbdb] bg-white p-3 shadow-xs"
                                    >
                                      <div className="flex gap-3">
                                        <div
                                          aria-hidden="true"
                                          className={`flex h-16 w-16 shrink-0 flex-col items-center justify-center rounded-xl bg-gradient-to-br ${visual.surfaceClass} ring-1 ring-inset ring-black/5`}
                                        >
                                          <span className="text-xs font-bold tracking-wide text-slate-800">
                                            {visual.monogram}
                                          </span>
                                        </div>

                                        <div className="min-w-0 flex-1">
                                          <div className="flex flex-wrap items-start justify-between gap-2">
                                            <div className="min-w-0">
                                              <p className="text-xs font-semibold text-slate-900">
                                                {product.name}
                                              </p>
                                              {product.category ? (
                                                <p className="mt-0.5 text-[11px] text-slate-500">
                                                  {product.category}
                                                </p>
                                              ) : null}
                                            </div>
                                            <p className="text-xs font-bold tabular-nums text-slate-900">
                                              {formatMoney(
                                                product.price,
                                                product.currency
                                              )}
                                            </p>
                                          </div>

                                          <div className="mt-2 flex flex-wrap items-center gap-2">
                                            {product.stock_status ===
                                            "untracked" ? (
                                              <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-600">
                                                Availability pending
                                              </span>
                                            ) : (
                                              <StockStatusBadge
                                                status={product.stock_status}
                                              />
                                            )}
                                            <span className="text-[11px] text-slate-600 tabular-nums">
                                              {product.available_quantity !==
                                              null
                                                ? `${product.available_quantity} available`
                                                : "Stock unavailable"}
                                            </span>
                                          </div>
                                        </div>
                                      </div>

                                      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2.5">
                                        <div className="inline-flex items-center rounded-lg border border-slate-200 bg-slate-50">
                                          <button
                                            type="button"
                                            aria-label={`Decrease quantity for ${product.name}`}
                                            onClick={() =>
                                              setQtyDraftByProduct((prev) => ({
                                                ...prev,
                                                [product.product_id]: Math.max(
                                                  1,
                                                  selectedQty - 1
                                                ),
                                              }))
                                            }
                                            className="flex h-7 w-7 items-center justify-center text-slate-600 hover:text-slate-900"
                                          >
                                            <MinusIcon className="h-3 w-3" />
                                          </button>
                                          <input
                                            aria-label={`Quantity for ${product.name}`}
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
                                            className="h-7 w-10 bg-transparent text-center text-xs font-medium text-slate-900 tabular-nums focus:outline-none"
                                          />
                                          <button
                                            type="button"
                                            aria-label={`Increase quantity for ${product.name}`}
                                            onClick={() =>
                                              setQtyDraftByProduct((prev) => ({
                                                ...prev,
                                                [product.product_id]: Math.min(
                                                  1000,
                                                  selectedQty + 1
                                                ),
                                              }))
                                            }
                                            className="flex h-7 w-7 items-center justify-center text-slate-600 hover:text-slate-900"
                                          >
                                            <PlusIcon className="h-3 w-3" />
                                          </button>
                                        </div>

                                        <button
                                          type="button"
                                          disabled={sendingMessage}
                                          onClick={() =>
                                            void handleSelectProductAndCheckStock(
                                              product,
                                              selectedQty
                                            )
                                          }
                                          className={`inline-flex h-7 items-center rounded-lg px-3 text-[11px] font-semibold transition-colors ${
                                            canSelect
                                              ? "bg-[#0095f6] text-white hover:bg-[#1877f2]"
                                              : "border border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
                                          } disabled:opacity-50`}
                                        >
                                          Check Stock
                                        </button>
                                      </div>
                                    </li>
                                  );
                                })}
                              </ul>
                            ) : null}

                            {/* Inline Checkout Card after Stock Check */}
                            {!isBuyer && isStockCheck && payload.can_order ? (
                              <div className="mt-3 rounded-2xl border border-[#dbdbdb] bg-white p-3">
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
                                    Order placed: #{confirmedOrderNo}
                                  </p>
                                ) : (
                                  <div className="mt-2.5 space-y-2.5">
                                    {needsPhoneInput ? (
                                      <div>
                                        <label
                                          htmlFor={`ig-phone-${msg.id}`}
                                          className="block text-[11px] font-medium text-slate-700"
                                        >
                                          Phone number
                                        </label>
                                        <input
                                          id={`ig-phone-${msg.id}`}
                                          type="tel"
                                          value={phoneByMsgId[msg.id] ?? ""}
                                          onChange={(e) =>
                                            setPhoneByMsgId((prev) => ({
                                              ...prev,
                                              [msg.id]: e.target.value,
                                            }))
                                          }
                                          placeholder="+91 98765 43210"
                                          className="mt-1 h-8 w-full rounded-lg border border-slate-300 bg-white px-2.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-[#0095f6]"
                                        />
                                      </div>
                                    ) : null}

                                    <div>
                                      <label
                                        htmlFor={`ig-addr-${msg.id}`}
                                        className="block text-[11px] font-medium text-slate-700"
                                      >
                                        Delivery address
                                      </label>
                                      <textarea
                                        id={`ig-addr-${msg.id}`}
                                        rows={2}
                                        value={addressByMsgId[msg.id] ?? ""}
                                        onChange={(e) =>
                                          setAddressByMsgId((prev) => ({
                                            ...prev,
                                            [msg.id]: e.target.value,
                                          }))
                                        }
                                        placeholder="Mayapuri, New Delhi"
                                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs text-slate-900 placeholder:text-slate-400 focus:border-[#0095f6]"
                                      />
                                    </div>

                                    <button
                                      type="button"
                                      disabled={confirmingMsgId === msg.id}
                                      onClick={() => void handleConfirmOrder(msg)}
                                      className="inline-flex min-h-8 w-full items-center justify-center rounded-lg bg-[#0095f6] px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-[#1877f2] disabled:opacity-50"
                                    >
                                      {confirmingMsgId === msg.id
                                        ? "Placing Order..."
                                        : "Confirm Order"}
                                    </button>
                                  </div>
                                )}
                              </div>
                            ) : null}

                            {/* Buyer-facing Instagram Order Receipt Pill (no seller/inventory links) */}
                            {!isBuyer && isOrderConfirmed && payload.order ? (
                              <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2">
                                <div className="min-w-0">
                                  <span className="font-mono text-xs font-semibold text-slate-900">
                                    #{payload.order.order_number}
                                  </span>
                                  {payload.order.items.length > 0 &&
                                  !msg.body?.startsWith(
                                    "Your order has been placed successfully!"
                                  ) ? (
                                    <p className="mt-0.5 text-xs text-slate-700">
                                      {payload.order.items
                                        .map(
                                          (item) =>
                                            `${item.product_name} × ${item.quantity}`
                                        )
                                        .join(", ")}{" "}
                                      ·{" "}
                                      {formatMoney(
                                        payload.order.total_amount,
                                        payload.order.currency
                                      )}
                                      {payload.delivery_address
                                        ? ` · ${payload.delivery_address}`
                                        : ""}
                                    </p>
                                  ) : null}
                                </div>
                                <OrderStatusBadge
                                  status={payload.order.status}
                                />
                              </div>
                            ) : null}
                          </div>
                        </div>
                        <span
                          className={`mt-1 px-2 text-[10px] text-slate-400 ${
                            !isBuyer ? "ml-9" : ""
                          }`}
                        >
                          {formatDateTime(msg.sent_at)}
                        </span>
                      </div>
                    );
                  })
                )}

                {sendingMessage ? (
                  <div className="flex items-center gap-2">
                    <span
                      aria-hidden="true"
                      className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-gradient-to-tr from-[#F58529] via-[#DD2A7B] to-[#8134AF] text-[10px] font-bold text-white"
                    >
                      KA
                    </span>
                    <div className="rounded-2xl rounded-bl-sm bg-[#efefef] px-4 py-2 text-xs text-slate-600">
                      Typing reply...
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

              {/* Quick prompts */}
              <div className="flex flex-wrap items-center gap-1.5 border-t border-[#efefef] bg-[#fafafa] px-4 py-2">
                <span className="text-[11px] font-medium text-slate-500">
                  Try:
                </span>
                {SAMPLE_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    disabled={sendingMessage}
                    onClick={() => void handleSendText(prompt)}
                    className="inline-flex min-h-7 items-center rounded-full border border-[#dbdbdb] bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-700 hover:border-pink-400 hover:text-pink-700 disabled:opacity-45"
                  >
                    {prompt}
                  </button>
                ))}
              </div>

              {/* Instagram-style rounded pill message composer */}
              <form
                ref={formRef}
                onSubmit={(event) => {
                  event.preventDefault();
                  void handleSendText(draft);
                }}
                className="border-t border-[#efefef] bg-white p-3 sm:px-4"
              >
                <label htmlFor={inputId} className="visually-hidden">
                  Instagram DM message
                </label>
                <div className="flex items-end gap-2 rounded-3xl border border-[#dbdbdb] bg-white px-4 py-2 focus-within:border-slate-400">
                  <textarea
                    id={inputId}
                    rows={1}
                    maxLength={4000}
                    disabled={sendingMessage}
                    value={draft}
                    onChange={(event) => setDraft(event.target.value)}
                    onCompositionEnd={(event) => {
                      lastCompositionEndRef.current = event.timeStamp;
                    }}
                    onKeyDown={handleKeyDown}
                    placeholder="Message..."
                    className="block max-h-28 min-h-[1.75rem] flex-1 resize-none bg-transparent py-1 text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none disabled:text-slate-400"
                  />
                  <button
                    type="submit"
                    disabled={sendingMessage || !draft.trim()}
                    className="inline-flex h-8 shrink-0 items-center justify-center rounded-full px-3 text-xs font-semibold text-[#0095f6] transition-colors hover:text-[#1877f2] disabled:cursor-not-allowed disabled:text-slate-300"
                  >
                    {sendingMessage ? "Sending..." : "Send"}
                  </button>
                </div>
              </form>
            </>
          )}
        </div>
      </section>

      {/* Start New Instagram DM Modal */}
      <ModalDialog
        open={newChatOpen}
        onClose={() => {
          if (!creatingChat) setNewChatOpen(false);
        }}
        title="New Instagram DM"
      >
        <form onSubmit={handleStartInstagramDm} className="space-y-4" noValidate>
          <p className="text-xs text-slate-600">
            Start or resume a simulated Instagram Direct Message conversation
            using the buyer&apos;s Instagram handle.
          </p>
          {newChatError ? <ErrorAlert message={newChatError} /> : null}

          <div>
            <label
              htmlFor={igHandleId}
              className="block text-sm font-medium text-slate-800"
            >
              Instagram handle{" "}
              <span aria-hidden="true" className="text-red-600">
                *
              </span>
            </label>
            <input
              id={igHandleId}
              type="text"
              required
              autoFocus
              value={igHandle}
              onChange={(e) => setIgHandle(e.target.value)}
              placeholder="@ananya.style"
              className="mt-1.5 block min-h-10 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-[#0095f6]"
            />
          </div>

          <div>
            <label
              htmlFor={buyerNameId}
              className="block text-sm font-medium text-slate-800"
            >
              Display name (optional)
            </label>
            <input
              id={buyerNameId}
              type="text"
              value={buyerName}
              onChange={(e) => setBuyerName(e.target.value)}
              placeholder="Ananya Rao"
              className="mt-1.5 block min-h-10 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-[#0095f6]"
            />
          </div>

          <div>
            <label
              htmlFor={buyerPhoneId}
              className="block text-sm font-medium text-slate-800"
            >
              Phone number (optional)
            </label>
            <input
              id={buyerPhoneId}
              type="tel"
              value={buyerPhone}
              onChange={(e) => setBuyerPhone(e.target.value)}
              placeholder="+91 98765 43210"
              className="mt-1.5 block min-h-10 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-[#0095f6]"
            />
            <p className="mt-1 text-xs text-slate-500">
              If left blank, phone number can be collected when placing an order.
            </p>
          </div>

          <div className="flex justify-end gap-2.5 border-t border-slate-200 pt-4">
            <button
              type="button"
              disabled={creatingChat}
              onClick={() => setNewChatOpen(false)}
              className="min-h-9 rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={creatingChat}
              className="min-h-9 rounded-lg bg-[#0095f6] px-4 py-2 text-xs font-semibold text-white hover:bg-[#1877f2] disabled:opacity-50"
            >
              {creatingChat ? "Starting..." : "Start DM"}
            </button>
          </div>
        </form>
      </ModalDialog>
    </div>
  );
}
