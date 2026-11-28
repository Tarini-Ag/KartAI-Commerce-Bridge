import type { Metadata } from "next";
import Link from "next/link";
import { ChannelsIcon } from "@/components/Icons";
import { PageHeader } from "@/components/UiPrimitives";

export const metadata: Metadata = {
  title: "Channels",
};

export default function ChannelsPage() {
  return (
    <div className="flex flex-col gap-6">
      <PageHeader
        title="Channels"
        description="WhatsApp Business and Instagram messaging connectors."
      />

      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs sm:p-8">
        <div className="flex items-start gap-4">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-red-50 text-red-600">
            <ChannelsIcon className="h-5 w-5" />
          </div>
          <div className="min-w-0 space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900">
                Channel APIs Awaiting Backend Support
              </h2>
              <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
                Stage 1 Placeholder
              </span>
            </div>
            <p className="max-w-2xl text-sm leading-relaxed text-slate-600">
              The PostgreSQL schema already includes the{" "}
              <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-800">
                channels
              </code>
              ,{" "}
              <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-800">
                conversations
              </code>
              , and{" "}
              <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-800">
                messages
              </code>{" "}
              tables for WhatsApp and Instagram, and customer records already
              store channel IDs. Channel management endpoints and webhook bridges
              will be added in later stages.
            </p>

            <div className="grid grid-cols-1 gap-4 pt-2 sm:grid-cols-2">
              <article className="rounded-lg border border-slate-200 bg-slate-50 p-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-slate-900">
                    WhatsApp Business
                  </h3>
                  <span className="rounded-full bg-white px-2 py-0.5 text-[11px] font-medium text-slate-600 ring-1 ring-slate-200">
                    Not Connected
                  </span>
                </div>
                <p className="mt-1.5 text-xs text-slate-600">
                  Awaiting{" "}
                  <code className="font-mono">/api/v1/channels</code> and
                  webhook endpoints. Existing customer{" "}
                  <code className="font-mono">whatsapp_id</code> values remain
                  viewable under Customers.
                </p>
              </article>

              <article className="rounded-lg border border-slate-200 bg-slate-50 p-4">
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-slate-900">
                    Instagram Messaging
                  </h3>
                  <span className="rounded-full bg-white px-2 py-0.5 text-[11px] font-medium text-slate-600 ring-1 ring-slate-200">
                    Not Connected
                  </span>
                </div>
                <p className="mt-1.5 text-xs text-slate-600">
                  Awaiting{" "}
                  <code className="font-mono">/api/v1/channels</code> and DM
                  webhook integration. Existing customer{" "}
                  <code className="font-mono">instagram_id</code> values remain
                  viewable under Customers.
                </p>
              </article>
            </div>

            <div className="pt-2">
              <Link
                href="/customers"
                className="inline-flex min-h-9 items-center rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Inspect Customer Channel IDs
              </Link>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
