import type { Metadata } from "next";
import { CheckoutView } from "@/components/storefront/CheckoutView";

export const metadata: Metadata = {
  title: "Checkout",
  description:
    "Review live store inventory and submit your order on KartAI Commerce Bridge.",
};

export default function ShopCheckoutPage() {
  return <CheckoutView />;
}
