import type { Metadata } from "next";
import { AssistantView } from "@/components/AssistantView";

export const metadata: Metadata = {
  title: "AI Assistant",
  description:
    "Demo Seller AI Assistant for today's orders, sales summary, and low-stock insights.",
};

export default function AssistantPage() {
  return <AssistantView />;
}
