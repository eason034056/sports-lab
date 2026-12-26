"use client";

import { useRef, useState, type KeyboardEvent, type ReactElement, type ReactNode } from "react";
import { flushSync } from "react-dom";

import { usePhone } from "../lib/use-phone";

const SECTIONS = [
  { id: "read", tab: "Our read" },
  { id: "log", tab: "Game log" },
  { id: "odds", tab: "Odds" },
] as const;

type SectionId = (typeof SECTIONS)[number]["id"];

/** Each section labels itself with a heading that has this id. */
export function sectionTitleId(id: SectionId): string {
  return `event-title-${id}`;
}

/** One column of sections. On a phone, tabs show one section at a time. */
export function EventSections(content: Record<SectionId, ReactNode>): ReactElement {
  const phone = usePhone();
  const [open, setOpen] = useState<SectionId>("read");
  const tabs = useRef<HTMLDivElement>(null);
  const panels = useRef<HTMLDivElement>(null);

  /** The tabs stay in view while the page scrolls, so a new section has to start below them. */
  function show(id: SectionId): void {
    flushSync(() => setOpen(id));
    if (tabs.current && panels.current) {
      if (panels.current.getBoundingClientRect().top < tabs.current.getBoundingClientRect().bottom) {
        panels.current.scrollIntoView();
      }
    }
  }

  function onKeyDown(event: KeyboardEvent): void {
    const index = SECTIONS.findIndex(({ id }) => id === open);
    const last = SECTIONS.length - 1;
    const target = {
      ArrowRight: index === last ? 0 : index + 1,
      ArrowLeft: index === 0 ? last : index - 1,
      Home: 0,
      End: last,
    }[event.key];
    const section = target === undefined ? undefined : SECTIONS[target];
    if (section) {
      event.preventDefault();
      show(section.id);
      document.getElementById(`event-tab-${section.id}`)?.focus();
    }
  }

  return (
    <>
      {phone ? (
        <div ref={tabs} className="event-tabs">
          <div role="tablist" aria-label="Event sections" onKeyDown={onKeyDown}>
            {SECTIONS.map(({ id, tab }) => (
              <button
                key={id}
                type="button"
                id={`event-tab-${id}`}
                role="tab"
                aria-selected={id === open}
                aria-controls={`event-${id}`}
                tabIndex={id === open ? 0 : -1}
                onClick={() => show(id)}
              >
                {tab}
              </button>
            ))}
          </div>
        </div>
      ) : null}
      <div ref={panels} className="event-panels">
        {SECTIONS.map(({ id }) => (
          <section
            key={id}
            id={`event-${id}`}
            className={`event-card event-section section-${id}`}
            data-testid={`event-${id}`}
            role={phone ? "tabpanel" : undefined}
            tabIndex={phone ? 0 : undefined}
            aria-labelledby={phone ? `event-tab-${id}` : sectionTitleId(id)}
            hidden={phone && id !== open}
          >
            {content[id]}
          </section>
        ))}
      </div>
    </>
  );
}
