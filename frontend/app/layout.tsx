import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import { NextIntlClientProvider } from "next-intl";
import { getLocale } from "next-intl/server";
import "./globals.css";
import { ToastProvider } from "@/app/components/ui/Toast";
import { ConfirmProvider } from "@/app/components/ui/ConfirmDialog";
import { AuthProvider } from "@/app/components/AuthProvider";
import { AuthGate } from "@/app/components/AuthGate";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Document Intelligence",
  description:
    "Ask questions about your documents and get answers with clickable source citations.",
};

// Runs before paint to set the theme class, avoiding a flash of the wrong theme.
// "system" (or unset) follows the OS; explicit "light"/"dark" override it.
const themeScript = `(function(){try{var t=localStorage.getItem('theme');var d=t==='dark'||((t===null||t==='system')&&window.matchMedia('(prefers-color-scheme: dark)').matches);document.documentElement.classList.toggle('dark',d);}catch(e){}})();`;

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const locale = await getLocale();
  return (
    <html
      lang={locale}
      suppressHydrationWarning
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body className="min-h-dvh flex flex-col">
        <NextIntlClientProvider>
          <ToastProvider>
            <ConfirmProvider>
              <AuthProvider>
                <AuthGate>{children}</AuthGate>
              </AuthProvider>
            </ConfirmProvider>
          </ToastProvider>
        </NextIntlClientProvider>
      </body>
    </html>
  );
}
