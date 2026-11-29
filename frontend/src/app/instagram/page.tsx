import type { Metadata } from "next";
import { InstagramSimulatorView } from "@/components/InstagramSimulatorView";

export const metadata: Metadata = {
  title: "Instagram DM Simulator",
  description:
    "Instagram Direct Messages buyer shopping simulator connected to KartAI live catalog, inventory, customers, and checkout.",
};

export default function InstagramPage() {
  return <InstagramSimulatorView />;
}
