import type { Metadata } from "next";
import Link from "next/link";
import { AssistantIcon } from "@/components/Icons";
import { PageHeader } from "@/components/UiPrimitives";

export const metadata: Metadata = {
  title: "AI Assistant",
};

export default function AssistantPage() {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="AI Assistant"
        description="Seller and buyer assistant tools — backend tool layer built, HTTP dashboard chat awaiting Stage 2."
      />

      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
        <div className="flex items-start gap-4">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-red-50 text-red-600">
            <AssistantIcon className="h-5 w-5" />
          </div>
          <div className="min-w-0 space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900">
                Awaiting Public Assistant HTTP Endpoint
              </h2>
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
                Stage 1 Placeholder
              </span>
            </div>
            <p className="max-w-2xl text-sm leading-relaxed text-slate-600">
              The backend assistant business tool layer (read-only product
              search, stock availability, order tracking, today&apos;s orders,
              sales summary, and low-stock queries) and OpenAI / Gemini
              provider adapters exist internally, while public HTTP chat routes
              and live LLM orchestration remain intentionally disconnected in
              Stage 1.
            </p>
            <div className="grid grid-cols-1 gap-3 pt-2 sm:grid-cols-2">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Available Now
                </p>
                <p className="mt-1 text-sm font-medium text-slate-900">
                  Direct Catalog, Stock &amp; Order Views
                </p>
                <p className="mt-1 text-xs text-slate-600">
                  All seller operational workflows are live via FastAPI REST
                  endpoints without LLM dependency.
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                  Upcoming Stage 2
                </p>
                <p className="mt-1 text-sm font-medium text-slate-900">
                  POST /api/v1/assistant/chat Console
                </p>
                <p className="mt-1 text-xs text-slate-600">
                  Will connect once the backend exposes an authenticated
                  assistant route with provider failover.
                </p>
              </div>
            </div>
            <div className="pt-2">
              <Link
                href="/"
                className="inline-flex min-h-9 items-center rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Back to Overview
              </Link>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
