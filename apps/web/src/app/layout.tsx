import "@fontsource/instrument-sans/latin-400.css";
import "@fontsource/instrument-sans/latin-500.css";
import "@fontsource/instrument-sans/latin-600.css";
import "@fontsource/instrument-sans/latin-700.css";
import "@fontsource/jetbrains-mono/latin-500.css";
import "@fontsource/jetbrains-mono/latin-600.css";
import "@fontsource/jetbrains-mono/latin-700.css";
import type { ReactElement, ReactNode } from "react";

import { SiteFrame } from "../components/site-frame";
import { siteMetadata } from "../lib/site";
import { SlipProvider } from "../lib/slip";
import "./globals.css";

export const metadata = siteMetadata;

export default function RootLayout({ children }: { children: ReactNode }): ReactElement {
  return (
    <html lang="en">
      <body>
        <SlipProvider>
          <SiteFrame>{children}</SiteFrame>
        </SlipProvider>
      </body>
    </html>
  );
}
