"use client";

import { usePathname } from "next/navigation";
import type { ReactElement, ReactNode } from "react";

import { NAV_ITEMS } from "../lib/domain";
import { DISCLAIMER } from "../lib/site";
import { useSlip } from "../lib/slip";

function normalize(path: string): string {
  if (path.length > 1 && path.endsWith("/")) {
    return path.slice(0, -1);
  }
  return path;
}

function isCurrent(href: string, pathname: string): boolean {
  const path = normalize(pathname);
  const target = normalize(href);
  if (target === "/") {
    return path === "/" || path === "/event";
  }
  return path === target;
}

function NavLinks({ placement }: { placement: "desktop" | "mobile" }): ReactElement {
  const pathname = usePathname();
  const slip = useSlip();
  return (
    <>
      {NAV_ITEMS.map((item) => {
        const labelId = `${placement}-${item.label.toLowerCase().replace(/\s+/g, "-")}`;
        return (
          <a
            key={item.href}
            href={item.href}
            className={placement === "desktop" ? "nav-link" : "tab-link"}
            aria-current={isCurrent(item.href, pathname) ? "page" : undefined}
            aria-labelledby={labelId}
          >
            {placement === "mobile" ? <span className="tab-mark" aria-hidden="true" /> : null}
            <span id={labelId}>{item.label}</span>
            {item.label === "Bet Slip" && slip.count > 0 ? (
              <span className="slip-badge" aria-label={`${slip.count} in slip`}>
                {slip.count}
              </span>
            ) : null}
          </a>
        );
      })}
    </>
  );
}

export function SiteFrame({ children }: { children: ReactNode }): ReactElement {
  return (
    <div className="app-frame">
      <header className="site-header">
        <div className="header-inner">
          <a className="brand" href="/">
            <span className="brand-mark">NV</span>
            <span className="brand-name">No-Vig</span>
            <span className="brand-league">NBA</span>
          </a>
          <nav className="desktop-nav" aria-label="Primary">
            <NavLinks placement="desktop" />
          </nav>
        </div>
      </header>
      <main className="page">{children}</main>
      <footer className="site-footer">
        <p>{DISCLAIMER}</p>
      </footer>
      <nav className="tab-bar" aria-label="Primary mobile">
        <NavLinks placement="mobile" />
      </nav>
    </div>
  );
}
