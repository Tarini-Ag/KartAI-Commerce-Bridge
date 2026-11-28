import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Dashboard | KartAI Commerce Bridge",
  description:
    "Operations dashboard for KartAI Commerce Bridge — unified omnichannel commerce control plane.",
};

export const viewport: Viewport = {
  colorScheme: "dark",
  themeColor: "#07090f",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="h-full antialiased">
      <body className="min-h-dvh flex flex-col bg-[#07090f] text-slate-100">
        {children}
      </body>
    </html>
  );
}
