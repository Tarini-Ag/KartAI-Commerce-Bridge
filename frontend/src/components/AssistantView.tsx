"use client";

import React, {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";
import { API_URL, ApiError, sendSellerAssistantMessage } from "@/lib/api";
import { shortUuid } from "@/lib/format";
import type {
  AssistantHistoryMessage,
  SellerAssistantToolTrace,
} from "@/lib/types";
import {
  AlertTriangleIcon,
  AssistantIcon,
  RefreshIcon,
  TrashIcon,
} from "./Icons";
import { useStoreContext } from "./StoreProvider";
import { LoadingCard, PageHeader, StoreRequiredCard } from "./UiPrimitives";

const STARTER_PROMPTS = [
  "How many orders did I receive today?",
  "Give me today's sales summary.",
  "Which products are low on stock?",
] as const;

const TOOL_LABELS: Record<string, string> = {
  get_todays_orders: "Today's Orders",
  get_sales_summary: "Sales Summary",
  get_low_stock_products: "Low-Stock Products",
};

const REQUEST_TIMEOUT_MS = 45_000;

interface ChatMessageItem {
  id: string;
  role: "user" | "assistant";
  content: string;
  provider?: string;
  model?: string;
  assistantMode?: "llm" | "tool_fallback";
  fallbackReason?: string | null;
  iterations?: number;
  toolCalls?: SellerAssistantToolTrace[];
}

interface FailedTurn {
  message: string;
  history: AssistantHistoryMessage[];
}

interface AssistantErrorState {
  title: string;
  detail: string;
}

function makeMessageId(): string {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  return `msg-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function mapAssistantClientError(err: unknown): AssistantErrorState {
  if (err instanceof DOMException && err.name === "AbortError") {
    return {
      title: "Request timed out",
      detail:
        "The assistant took too long to respond. Retry your message without creating a duplicate prompt.",
    };
  }

  if (err instanceof ApiError) {
    if (err.status === 0) {
      return {
        title: "Network connection error",
        detail: `Unable to reach backend at ${API_URL}. Verify the FastAPI server is running and retry.`,
      };
    }
    if (err.status === 503) {
      return {
        title: "Assistant provider unavailable",
        detail:
          err.message ||
          "The configured AI provider is unavailable or missing valid server credentials. Check backend configuration and try again.",
      };
    }
    if (err.status === 429) {
      return {
        title: "Provider rate limit or quota reached",
        detail:
          err.message ||
          "The AI provider is temporarily rate-limiting requests. Wait a moment and click Retry.",
      };
    }
    if (err.status === 504) {
      return {
        title: "Assistant provider timed out",
        detail:
          err.message ||
          "The AI provider timed out while generating a response. Click Retry to try again.",
      };
    }
    if (err.status === 502) {
      const isTemporaryOutage = err.message
        .toLowerCase()
        .includes("temporarily unavailable");
      return {
        title: isTemporaryOutage
          ? "AI provider temporarily unavailable"
          : "Provider response error",
        detail:
          err.message ||
          "The AI provider failed to complete the request cleanly. Click Retry to try again.",
      };
    }
    if (err.status === 500) {
      return {
        title: "Database-backed fallback error",
        detail:
          err.message ||
          "The database-backed fallback failed while recovering from an upstream provider error.",
      };
    }
    if (err.status === 403 || err.status === 404 || err.status === 422) {
      return {
        title: "Unable to run assistant turn",
        detail: err.message,
      };
    }
    return {
      title: `Request error (HTTP ${err.status})`,
      detail: err.message,
    };
  }

  return {
    title: "Unexpected error",
    detail:
      err instanceof Error
        ? err.message
        : "An unexpected error occurred while contacting the seller assistant.",
  };
}

export function AssistantView() {
  const { storeId, hydrated, demoStore, isDemoStoreActive } = useStoreContext();

  const [messagesByStore, setMessagesByStore] = useState<
    Record<string, ChatMessageItem[]>
  >({});
  const [draft, setDraft] = useState("");
  const [pending, setPending] = useState(false);
  const [errorState, setErrorState] = useState<AssistantErrorState | null>(
    null
  );
  const [failedTurn, setFailedTurn] = useState<FailedTurn | null>(null);

  const formRef = useRef<HTMLFormElement>(null);
  const endOfMessagesRef = useRef<HTMLDivElement>(null);
  const activeControllerRef = useRef<AbortController | null>(null);
  const lastCompositionEndAtRef = useRef<number | null>(null);

  const inputId = useId();
  const hintId = useId();
  const listLabelId = useId();

  const messages = storeId ? messagesByStore[storeId] ?? [] : [];

  useEffect(() => {
    endOfMessagesRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, pending, errorState]);

  useEffect(() => {
    // Abort in-flight request if store switches or view unmounts.
    return () => {
      activeControllerRef.current?.abort();
      activeControllerRef.current = null;
    };
  }, [storeId]);

  const executeTurn = useCallback(
    async (
      targetStoreId: string,
      userText: string,
      historySnapshot: AssistantHistoryMessage[]
    ) => {
      activeControllerRef.current?.abort();
      const controller = new AbortController();
      activeControllerRef.current = controller;

      const timeoutId = window.setTimeout(() => {
        controller.abort(new DOMException("Assistant request timed out", "AbortError"));
      }, REQUEST_TIMEOUT_MS);

      setPending(true);
      setErrorState(null);

      try {
        const response = await sendSellerAssistantMessage(
          {
            store_id: targetStoreId,
            message: userText,
            history: historySnapshot,
          },
          controller.signal
        );

        if (controller.signal.aborted) return;

        setFailedTurn(null);
        setMessagesByStore((prev) => ({
          ...prev,
          [targetStoreId]: [
            ...(prev[targetStoreId] ?? []),
            {
              id: makeMessageId(),
              role: "assistant",
              content: response.message,
              provider: response.provider,
              model: response.model,
              assistantMode: response.assistant_mode ?? "llm",
              fallbackReason: response.fallback_reason ?? null,
              iterations: response.iterations,
              toolCalls: response.tool_calls,
            },
          ],
        }));
      } catch (err) {
        if (
          controller.signal.aborted &&
          !(err instanceof DOMException && err.name === "AbortError")
        ) {
          return;
        }
        setFailedTurn({
          message: userText,
          history: historySnapshot,
        });
        setErrorState(mapAssistantClientError(err));
      } finally {
        window.clearTimeout(timeoutId);
        if (activeControllerRef.current === controller) {
          activeControllerRef.current = null;
          setPending(false);
        }
      }
    },
    []
  );

  const sendMessage = useCallback(
    (rawText: string) => {
      if (!storeId || pending) return;
      const cleaned = rawText.trim();
      if (!cleaned) return;

      const historySnapshot: AssistantHistoryMessage[] = (
        messagesByStore[storeId] ?? []
      ).map((item) => ({
        role: item.role,
        content: item.content,
      }));

      setDraft("");
      setFailedTurn(null);
      setMessagesByStore((prev) => ({
        ...prev,
        [storeId]: [
          ...(prev[storeId] ?? []),
          {
            id: makeMessageId(),
            role: "user",
            content: cleaned,
          },
        ],
      }));

      void executeTurn(storeId, cleaned, historySnapshot);
    },
    [storeId, pending, messagesByStore, executeTurn]
  );

  const handleRetry = useCallback(() => {
    if (!storeId || !failedTurn || pending) return;
    void executeTurn(storeId, failedTurn.message, failedTurn.history);
  }, [storeId, failedTurn, pending, executeTurn]);

  const handleClearConversation = useCallback(() => {
    if (!storeId || pending) return;
    setMessagesByStore((prev) => ({
      ...prev,
      [storeId]: [],
    }));
    setErrorState(null);
    setFailedTurn(null);
    setDraft("");
  }, [storeId, pending]);

  const handleFormSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    sendMessage(draft);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();

      if (event.nativeEvent.isComposing) {
        return;
      }
      if (
        lastCompositionEndAtRef.current !== null &&
        Math.abs(event.timeStamp - lastCompositionEndAtRef.current) < 50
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
          title="AI Assistant"
          description="Ask read-only operational questions about today's orders, realized sales, and low-stock products."
        />
        <LoadingCard label="Restoring connected store context..." />
      </div>
    );
  }

  if (!storeId) {
    return (
      <div className="flex flex-col gap-6">
        <PageHeader
          title="AI Assistant"
          description="Ask read-only operational questions about today's orders, realized sales, and low-stock products."
        />
        <StoreRequiredCard sectionName="Seller AI Assistant" />
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        title="AI Assistant"
        description="Read-only Seller Operations Assistant for orders, realized sales summaries, and low-stock alerts."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex min-h-8 items-center gap-1.5 rounded-full bg-red-50 px-3 py-1 text-xs font-semibold text-red-700 ring-1 ring-inset ring-red-600/20">
              Demo Seller Assistant
            </span>
            <button
              type="button"
              disabled={pending || messages.length === 0}
              onClick={handleClearConversation}
              className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition-colors hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-45"
            >
              <TrashIcon className="h-3.5 w-3.5" />
              Clear Chat
            </button>
          </div>
        }
      />

      {!isDemoStoreActive && demoStore ? (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900"
        >
          <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
          <span>
            Connected store ({shortUuid(storeId)}) differs from the configured
            demo store ({demoStore.name}). In demo mode,{" "}
            <code className="font-mono">POST /api/v1/assistant/seller/chat</code>{" "}
            only accepts requests scoped to the configured demo store.
          </span>
        </div>
      ) : null}

      <section
        aria-labelledby={listLabelId}
        className="flex flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-xs"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 bg-slate-50/70 px-4 py-3 sm:px-5">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-red-600 text-white shadow-xs">
              <AssistantIcon className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <h2
                id={listLabelId}
                className="truncate text-sm font-semibold text-slate-900"
              >
                {demoStore && isDemoStoreActive
                  ? `${demoStore.name} · Seller Copilot`
                  : `Store ${shortUuid(storeId)} · Seller Copilot`}
              </h2>
              <p className="truncate text-xs text-slate-500">
                Demo seller assistant · Read-only database tools · Replies come
                only from the live backend provider
              </p>
            </div>
          </div>

          <span className="rounded-md border border-slate-200 bg-white px-2 py-1 font-mono text-[11px] text-slate-600">
            role=seller
          </span>
        </div>

        <div className="shop-scroll-region min-h-[22rem] max-h-[56dvh] flex-1 space-y-4 px-4 py-5 sm:px-6">
          {messages.length === 0 ? (
            <div className="flex h-full min-h-[16rem] flex-col items-center justify-center text-center">
              <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-red-50 text-red-600">
                <AssistantIcon className="h-6 w-6" />
              </div>
              <h3 className="mt-4 text-sm font-semibold text-slate-900">
                Ask about your store operations
              </h3>
              <p className="mt-1 max-w-md text-xs leading-relaxed text-slate-600">
                This demo seller assistant uses read-only store tools to check
                today&apos;s orders, realized revenue vs. pending orders, and
                low-stock inventory.
              </p>

              <div className="mt-5 flex max-w-xl flex-wrap justify-center gap-2">
                {STARTER_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    disabled={pending}
                    onClick={() => sendMessage(prompt)}
                    className="inline-flex min-h-9 items-center rounded-full border border-slate-200 bg-slate-50 px-3.5 py-1.5 text-xs font-medium text-slate-800 transition-colors hover:border-red-300 hover:bg-red-50 hover:text-red-800 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <ul role="list" className="space-y-4">
              {messages.map((item) => {
                const isUser = item.role === "user";
                return (
                  <li
                    key={item.id}
                    className={`flex flex-col ${
                      isUser ? "items-end" : "items-start"
                    }`}
                  >
                    <div
                      className={`max-w-[90%] rounded-2xl px-4 py-3 text-sm leading-relaxed sm:max-w-[78%] ${
                        isUser
                          ? "rounded-br-sm bg-slate-900 text-white"
                          : "rounded-bl-sm border border-slate-200 bg-slate-50 text-slate-900"
                      }`}
                    >
                      <div className="mb-1 flex flex-wrap items-center gap-2">
                        <p className="text-[11px] font-semibold uppercase tracking-wider opacity-70">
                          {isUser ? "You (Seller)" : "KartAI Seller Assistant"}
                        </p>
                        {!isUser && item.assistantMode === "tool_fallback" ? (
                          <span className="inline-flex items-center rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-semibold text-amber-900 ring-1 ring-inset ring-amber-600/25">
                            Database-backed fallback
                          </span>
                        ) : null}
                      </div>
                      <p className="whitespace-pre-wrap break-words">
                        {item.content}
                      </p>

                      {!isUser && item.toolCalls && item.toolCalls.length > 0 ? (
                        <div className="mt-3 flex flex-wrap items-center gap-1.5 border-t border-slate-200/80 pt-2.5">
                          <span className="text-[11px] font-medium text-slate-500">
                            Tools used:
                          </span>
                          {item.toolCalls.map((trace) => (
                            <span
                              key={trace.call_id}
                              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${
                                trace.status === "executed"
                                  ? "bg-emerald-50 text-emerald-700 ring-emerald-600/20"
                                  : "bg-amber-50 text-amber-800 ring-amber-600/20"
                              }`}
                            >
                              <span
                                aria-hidden="true"
                                className={`h-1.5 w-1.5 rounded-full ${
                                  trace.status === "executed"
                                    ? "bg-emerald-500"
                                    : "bg-amber-500"
                                }`}
                              />
                              {TOOL_LABELS[trace.tool_name] ?? trace.tool_name}
                            </span>
                          ))}
                        </div>
                      ) : null}
                    </div>

                    {!isUser && (item.provider || item.model) ? (
                      <p className="mt-1 px-1 text-[11px] text-slate-400">
                        {item.assistantMode === "tool_fallback"
                          ? "Database-backed fallback"
                          : item.provider}
                        {item.model ? ` · ${item.model}` : ""}
                        {item.iterations
                          ? ` · ${item.iterations} ${
                              item.iterations === 1 ? "turn" : "turns"
                            }`
                          : ""}
                      </p>
                    ) : null}
                  </li>
                );
              })}

              {pending ? (
                <li className="flex items-start">
                  <div
                    role="status"
                    aria-label="Waiting for assistant response"
                    className="inline-flex items-center gap-2.5 rounded-2xl rounded-bl-sm border border-slate-200 bg-slate-50 px-4 py-3 text-xs font-medium text-slate-600"
                  >
                    <span
                      aria-hidden="true"
                      className="h-2 w-2 animate-ping rounded-full bg-red-600"
                    />
                    <span>Querying store data and generating response...</span>
                  </div>
                </li>
              ) : null}
            </ul>
          )}

          <div ref={endOfMessagesRef} />
        </div>

        {errorState ? (
          <div
            role="alert"
            className="mx-4 mb-3 flex flex-col gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-900 sm:mx-6 sm:flex-row sm:items-center sm:justify-between"
          >
            <div className="flex items-start gap-2.5">
              <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0 text-red-600" />
              <div className="space-y-0.5">
                <p className="font-semibold">{errorState.title}</p>
                <p className="text-red-800">{errorState.detail}</p>
              </div>
            </div>
            {failedTurn ? (
              <button
                type="button"
                disabled={pending}
                onClick={handleRetry}
                className="inline-flex min-h-8 shrink-0 items-center justify-center gap-1.5 rounded-lg border border-red-300 bg-white px-3 py-1.5 text-xs font-semibold text-red-700 transition-colors hover:bg-red-100 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <RefreshIcon className="h-3.5 w-3.5" />
                Retry
              </button>
            ) : null}
          </div>
        ) : null}

        {messages.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5 border-t border-slate-100 bg-slate-50/40 px-4 py-2 sm:px-6">
            <span className="text-[11px] font-medium text-slate-500">
              Quick prompts:
            </span>
            {STARTER_PROMPTS.map((prompt) => (
              <button
                key={prompt}
                type="button"
                disabled={pending}
                onClick={() => sendMessage(prompt)}
                className="inline-flex min-h-7 items-center rounded-full border border-slate-200 bg-white px-2.5 py-0.5 text-[11px] font-medium text-slate-700 transition-colors hover:border-red-300 hover:text-red-700 disabled:cursor-not-allowed disabled:opacity-45"
              >
                {prompt}
              </button>
            ))}
          </div>
        ) : null}

        <form
          ref={formRef}
          onSubmit={handleFormSubmit}
          className="border-t border-slate-200 bg-white p-4 sm:px-6"
        >
          <div className="flex flex-col gap-2">
            <label
              htmlFor={inputId}
              className="text-xs font-medium text-slate-700"
            >
              Ask the Seller AI Assistant
            </label>
            <div className="flex flex-col gap-2.5 sm:flex-row sm:items-end">
              <div className="min-w-0 flex-1">
                <textarea
                  id={inputId}
                  name="message"
                  rows={2}
                  maxLength={4000}
                  disabled={pending}
                  value={draft}
                  onChange={(event) => setDraft(event.target.value)}
                  onCompositionEnd={(event) => {
                    lastCompositionEndAtRef.current = event.timeStamp;
                  }}
                  onKeyDown={handleKeyDown}
                  aria-describedby={hintId}
                  placeholder="Ask about today's orders, realized revenue, or low-stock products..."
                  className="block min-h-[3.25rem] w-full resize-y rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:border-red-600 disabled:bg-slate-50 disabled:text-slate-500"
                />
              </div>

              <button
                type="submit"
                disabled={pending || !draft.trim()}
                className="inline-flex min-h-11 shrink-0 items-center justify-center gap-2 rounded-xl bg-red-600 px-5 py-2.5 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-red-700 disabled:cursor-not-allowed disabled:bg-slate-300 disabled:text-slate-600"
              >
                {pending ? "Sending..." : "Send"}
              </button>
            </div>
            <p id={hintId} className="text-[11px] text-slate-500">
              Press <kbd className="rounded border border-slate-300 px-1 font-mono text-[10px]">Enter</kbd>{" "}
              to send,{" "}
              <kbd className="rounded border border-slate-300 px-1 font-mono text-[10px]">
                Shift+Enter
              </kbd>{" "}
              for a new line.
            </p>
          </div>
        </form>
      </section>
    </div>
  );
}
