"use client";

import React, { Suspense } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { CartIcon } from "../Icons";
import { CartDrawer } from "./CartDrawer";
import { useStorefront } from "./StorefrontProvider";

function ShopNavLink() {
  const pathname = usePathname();
  const isShopPage = pathname === "/shop";
  return (
    <Link
      href="/shop"
      aria-current={isShopPage ? "page" : undefined}
      className={`relative inline-flex min-h-10 items-center rounded-full px-4 py-2 text-sm font-medium transition-colors ${
        isShopPage
          ? "bg-stone-100 font-semibold text-slate-900 underline decoration-red-600 decoration-2 underline-offset-4"
          : "text-slate-600 hover:bg-stone-100 hover:text-slate-900"
      }`}
    >
      Shop
    </Link>
  );
}

export function StorefrontShell({ children }: { children: React.ReactNode }) {
  const { storeState, hydrated, cartItemCount, openCart } = useStorefront();

  const storeSubtitle =
    storeState.status === "ready"
      ? storeState.store.name
      : storeState.status === "loading"
        ? "Loading store..."
        : "Storefront";

  return (
    <div className="flex min-h-dvh flex-col bg-[#faf9f6] text-slate-900">
      <a href="#shop-main" className="skip-link visually-hidden">
        Skip to storefront catalogue
      </a>

      <header className="sticky top-0 z-20 border-b border-stone-200/90 bg-white/95 backdrop-blur">
        <div className="mx-auto flex min-h-16 w-full max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-2.5 sm:px-6 lg:px-8">
          <Link
            href="/shop"
            className="flex min-w-0 items-center gap-3 rounded-lg py-1 pr-2 transition-opacity hover:opacity-85"
          >
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-red-600 text-xs font-bold tracking-tight text-white shadow-xs">
              KA
            </div>
            <div className="min-w-0">
              <span className="block truncate text-base font-bold tracking-tight text-slate-900">
                KartAI
              </span>
              <span className="block truncate text-[11px] font-medium text-slate-500">
                {storeSubtitle}
              </span>
            </div>
          </Link>

          <nav
            aria-label="Storefront"
            className="flex items-center gap-2 sm:gap-4"
          >
            <Suspense
              fallback={
                <Link
                  href="/shop"
                  className="relative inline-flex min-h-10 items-center rounded-full px-4 py-2 text-sm font-medium text-slate-600 transition-colors hover:bg-stone-100 hover:text-slate-900"
                >
                  Shop
                </Link>
              }
            >
              <ShopNavLink />
            </Suspense>

            <button
              type="button"
              onClick={openCart}
              aria-haspopup="dialog"
              aria-controls="storefront-cart-drawer"
              aria-label={`Cart (${hydrated ? cartItemCount : 0} ${
                hydrated && cartItemCount === 1 ? "item" : "items"
              })`}
              className="inline-flex min-h-10 items-center gap-2 rounded-full border border-slate-900 bg-slate-900 px-4 py-2 text-sm font-semibold text-white shadow-xs transition-colors hover:bg-slate-800"
            >
              <CartIcon className="h-4 w-4 shrink-0" />
              <span>Cart</span>
              <span className="inline-flex min-w-5 items-center justify-center rounded-full bg-red-500 px-1.5 py-0.5 text-[11px] font-bold leading-none tabular-nums text-white">
                {hydrated ? cartItemCount : 0}
              </span>
            </button>
          </nav>
        </div>
      </header>

      <main
        id="shop-main"
        tabIndex={-1}
        className="mx-auto flex w-full max-w-7xl flex-1 flex-col px-4 py-6 sm:px-6 sm:py-8 lg:px-8"
      >
        {children}
      </main>

      <footer className="border-t border-stone-200 bg-white">
        <div className="mx-auto flex w-full max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-5 text-xs text-slate-500 sm:px-6 lg:px-8">
          <p className="font-medium text-slate-700">
            KartAI Commerce Bridge Storefront
            {storeState.status === "ready"
              ? ` · ${storeState.store.name}`
              : ""}
          </p>
          <p>
            {storeState.status === "ready"
              ? `Currency: ${storeState.store.default_currency} · Live inventory sync`
              : "Customer Catalogue"}
          </p>
        </div>
      </footer>

      <CartDrawer />
    </div>
  );
}
