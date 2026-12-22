"use client";

import { useEffect, useState, type ReactElement } from "react";

import { downloadSharePng, SHARE_FOOTER, SHARE_TITLE, type ShareCardModel } from "../lib/share-card";
import type { SlipItem } from "../lib/slip-types";
import { useSlip } from "../lib/slip";
import {
  formatShareDate,
  sharePicks,
  slipDetail,
  slipEdge,
  slipEventHref,
  slipPlayer,
  slipPrediction,
  slipSummary,
} from "../lib/slip-view";

export function SlipBoard(): ReactElement {
  const slip = useSlip();
  return (
    <section className="slip-page">
      <header className="page-head">
        <div>
          <h1>Bet Slip</h1>
          <p className="muted">Your saved picks for tonight.</p>
        </div>
      </header>
      {!slip.ready ? <p className="loading">Loading saved picks…</p> : null}
      {slip.ready && slip.items.length === 0 ? <EmptySlip /> : null}
      {slip.ready && slip.items.length > 0 ? (
        <FilledSlip items={slip.items} onRemove={slip.remove} onClear={slip.clear} />
      ) : null}
    </section>
  );
}

function EmptySlip(): ReactElement {
  return (
    <div className="slip-empty">
      <h2>Nothing saved yet</h2>
      <p>Open Daily Picks and save a player stat. It stays on this device until you remove it.</p>
      <a className="pill-cta" href="/picks/">
        Browse Daily Picks
      </a>
    </div>
  );
}

function FilledSlip({
  items,
  onRemove,
  onClear,
}: {
  items: readonly SlipItem[];
  onRemove: (propId: string) => void;
  onClear: () => void;
}): ReactElement {
  const summary = slipSummary(items);
  const [dateLabel, setDateLabel] = useState("Tonight");
  const [exportNote, setExportNote] = useState<{ kind: "saved" | "failed"; message: string } | null>(null);

  useEffect(() => {
    setDateLabel(formatShareDate(new Date()));
  }, []);

  const card: ShareCardModel = { dateLabel, picks: sharePicks(items) };
  const average =
    summary.averageAbsoluteEdge === null ? "—" : summary.averageAbsoluteEdge.toFixed(1);

  return (
    <div className="slip-layout">
      <div className="slip-list-col">
        <div className="slip-list">
          {items.map((item) => (
            <SlipCard key={item.propId} item={item} onRemove={onRemove} />
          ))}
        </div>
        <button type="button" className="slip-clear" onClick={onClear}>
          Clear all
        </button>
      </div>
      <aside className="slip-side">
        <section className="slip-summary" aria-label="Slip summary">
          <SummaryStat label="Picks" value={String(summary.count)} />
          <SummaryStat label="Avg |edge|" value={average} />
          <SummaryStat label="Over / Under" value={`${summary.over} / ${summary.under}`} />
        </section>
        <SharePreview card={card} />
        <button
          type="button"
          className="pill-cta"
          onClick={() => {
            const saved = downloadSharePng(card);
            setExportNote(
              saved === "saved"
                ? { kind: "saved", message: "Share card downloaded." }
                : { kind: "failed", message: "The share card could not be saved in this browser." },
            );
          }}
        >
          Download PNG
        </button>
        {exportNote ? (
          <p className={exportNote.kind === "saved" ? "slip-export-ok" : "slip-export-error"} role="status">
            {exportNote.message}
          </p>
        ) : null}
      </aside>
    </div>
  );
}

function SlipCard({ item, onRemove }: { item: SlipItem; onRemove: (propId: string) => void }): ReactElement {
  const player = slipPlayer(item);
  const href = slipEventHref(item);
  const detail = slipDetail(item);
  const prediction = slipPrediction(item);
  const edge = slipEdge(item);
  const edgeClass = item.lean === "Under" ? "slip-mono edge-under" : "slip-mono edge-over";
  return (
    <article className="slip-card">
      <div className="slip-card-main">
        {item.team ? <span className="team-badge">{item.team}</span> : null}
        <div className="slip-card-copy">
          {href ? <a href={href}>{player}</a> : <strong>{player}</strong>}
          {detail ? <p className="slip-detail">{detail}</p> : null}
          {item.matchup ? <p className="pick-meta">{item.matchup}</p> : null}
        </div>
      </div>
      <div className="slip-stats">
        <div>
          <span className="eyebrow">Prediction</span>
          <span className="slip-mono">{prediction ?? "—"}</span>
        </div>
        <div>
          <span className="eyebrow">Edge</span>
          <span className={edge ? edgeClass : "slip-mono"}>{edge ?? "—"}</span>
        </div>
      </div>
      <button type="button" className="slip-remove" aria-label={`Remove ${player}`} onClick={() => onRemove(item.propId)}>
        ×
      </button>
    </article>
  );
}

function SummaryStat({ label, value }: { label: string; value: string }): ReactElement {
  return (
    <div className="slip-stat">
      <span className="eyebrow">{label}</span>
      <p className="slip-stat-value">{value}</p>
    </div>
  );
}

function SharePreview({ card }: { card: ShareCardModel }): ReactElement {
  return (
    <section className="share-card" aria-label="Share card preview">
      <div>
        <h2>{SHARE_TITLE}</h2>
        <p className="share-date">{card.dateLabel}</p>
      </div>
      <div className="share-picks">
        {card.picks.map((pick, index) => (
          <div key={`${pick.player}-${pick.detail}-${index}`} className="share-pick">
            <div className="share-pick-copy">
              <p className="share-player">{pick.player}</p>
              {pick.detail ? <p className="share-detail">{pick.detail}</p> : null}
            </div>
            {pick.stat ? <p className="share-stat">{pick.stat}</p> : null}
          </div>
        ))}
      </div>
      <p className="share-foot">{SHARE_FOOTER}</p>
    </section>
  );
}
