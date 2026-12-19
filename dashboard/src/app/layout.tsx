import type { Metadata } from "next";
import "@fontsource/chivo/400.css";
import "@fontsource/chivo/600.css";
import "@fontsource/chivo/700.css";
import "./globals.css";

export const metadata: Metadata = {
  title: "Job hunt ops",
  description: "Read-only status of the job search and of sending, on this computer.",
  robots: { index: false, follow: false },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
