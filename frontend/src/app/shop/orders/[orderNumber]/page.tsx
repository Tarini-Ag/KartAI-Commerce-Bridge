import { Suspense } from "react";
import type { Metadata } from "next";
import { OrderConfirmationView } from "@/components/storefront/OrderConfirmationView";
import { LoadingCard } from "@/components/UiPrimitives";

export const metadata: Metadata = {
  title: "Order Confirmation",
  description:
    "View your storefront order confirmation summary on KartAI Commerce Bridge.",
};

export default function ShopOrderConfirmationPage() {
  return (
    <Suspense fallback={<LoadingCard label="Loading order confirmation..." />}>
      <OrderConfirmationView />
    </Suspense>
  );
}
