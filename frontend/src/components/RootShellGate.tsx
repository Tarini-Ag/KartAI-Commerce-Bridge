"use client";

import React from "react";
import { usePathname } from "next/navigation";
import { AppShell } from "./AppShell";
import { StoreProvider } from "./StoreProvider";

export function RootShellGate({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const isStorefront = pathname === "/shop" || pathname.startsWith("/shop/");

  if (isStorefront) {
    return <>{children}</>;
  }

  return (
    <StoreProvider>
      <AppShell>{children}</AppShell>
    </StoreProvider>
  );
}
