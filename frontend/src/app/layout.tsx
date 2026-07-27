import type { Metadata, Viewport } from "next";

import { Providers } from "./providers";
import "@/styles/tokens.css";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "AstraSocial", template: "%s · AstraSocial" },
  description:
    "An Instagram + Telegram hybrid: a ranked media feed and realtime messaging in one place.",
  applicationName: "AstraSocial",
  manifest: "/manifest.webmanifest",
  appleWebApp: { capable: true, statusBarStyle: "black-translucent", title: "AstraSocial" },
  openGraph: { type: "website", siteName: "AstraSocial" },
  // Nothing here should be indexed until a deployment decides otherwise.
  robots: { index: false, follow: false },
  formatDetection: { telephone: false },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  // Pinch-zoom is never disabled: `maximumScale: 1` is an accessibility failure
  // (WCAG 1.4.4) that a lot of apps ship by copying a boilerplate meta tag.
  maximumScale: 5,
  userScalable: true,
  viewportFit: "cover", // so env(safe-area-inset-*) actually reports the notch
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f2f2f7" },
    { media: "(prefers-color-scheme: dark)", color: "#000000" },
  ],
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    // lang/dir are the server's best guess; the session store corrects them on hydrate
    // once the user's stored preference is known.
    <html lang="en" dir="ltr" suppressHydrationWarning>
      <head>
        {/* Applied before first paint so a dark-mode user never sees a white flash.
            An inline script is the only way to beat the first paint — a React effect
            runs too late. */}
        <script
          dangerouslySetInnerHTML={{
            __html: `
(function(){
  try {
    var stored = JSON.parse(localStorage.getItem('astra.session') || '{}').state || {};
    if (stored.theme && stored.theme !== 'system') {
      document.documentElement.setAttribute('data-theme', stored.theme);
    }
    if (stored.accentHue) {
      document.documentElement.style.setProperty('--accent-h', String(stored.accentHue));
    }
    if (stored.locale) {
      document.documentElement.setAttribute('lang', stored.locale);
      document.documentElement.setAttribute('dir', stored.locale === 'fa' ? 'rtl' : 'ltr');
    }
  } catch (e) {}
})();
            `.trim(),
          }}
        />
      </head>
      <body>
        <a href="#main" className="skip-link">
          Skip to content
        </a>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
