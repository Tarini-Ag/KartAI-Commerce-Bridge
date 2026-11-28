import type { Metadata, Viewport } from "next";
import { StoreProvider } from "@/components/StoreProvider";
import { AppShell } from "@/components/AppShell";
import "./globals.css";

export const metadata: Metadata = {
  title: {
    default: "Overview | KartAI Commerce Bridge",
    template: "%s | KartAI Commerce Bridge",
  },
  description:
    "Seller operations dashboard for KartAI Commerce Bridge — manage catalog, stock, orders, and customers.",
};

export const viewport: Viewport = {
  colorScheme: "light",
  themeColor: "#16181d",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-dvh bg-[#f6f7f9] text-slate-900">
        <StoreProvider>
          <AppShell>{children}</AppShell>
        </StoreProvider>
      </body>
    </html>
  );
}
