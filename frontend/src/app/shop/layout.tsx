import type { Metadata } from "next";
import { StorefrontProvider } from "@/components/storefront/StorefrontProvider";
import { StorefrontShell } from "@/components/storefront/StorefrontShell";

export const metadata: Metadata = {
  title: "Shop",
  description:
    "Browse active products with live inventory and add items to your cart on KartAI Commerce Bridge.",
};

export default function ShopLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <StorefrontProvider>
      <StorefrontShell>{children}</StorefrontShell>
    </StorefrontProvider>
  );
}
