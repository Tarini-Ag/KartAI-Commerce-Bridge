import type { Metadata } from "next";
import { ChannelsSimulatorView } from "@/components/ChannelsSimulatorView";

export const metadata: Metadata = {
  title: "Channels · WhatsApp Simulator",
  description:
    "WhatsApp Simulator (Demo Mode) connected to KartAI live catalog, inventory, customers, and checkout.",
};

export default function ChannelsPage() {
  return <ChannelsSimulatorView />;
}
