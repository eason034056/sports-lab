"use client";

import { useState, type ReactElement } from "react";

import {
  canCopyImage,
  canShareImage,
  copyImage,
  downloadImage,
  SHARE_FOOTER,
  SHARE_TITLE,
  shareImage,
  type ShareCard,
} from "../lib/share-card";

type Action = { label: string; run: (card: ShareCard) => Promise<void>; done: string; failed: string };

const DOWNLOAD: Action = {
  label: "Download PNG",
  run: downloadImage,
  done: "Image downloaded.",
  failed: "This browser couldn't make the image.",
};

const COPY: Action = {
  label: "Copy image",
  run: copyImage,
  done: "Image copied.",
  failed: "The image couldn't be copied. Try Download PNG.",
};

const SHARE: Action = {
  label: "Share",
  run: shareImage,
  done: "",
  failed: "The image couldn't be shared. Try Download PNG.",
};

export function SharePanel({ card }: { card: ShareCard }): ReactElement {
  const [message, setMessage] = useState("");
  const others = [...(canCopyImage() ? [COPY] : []), ...(canShareImage() ? [SHARE] : [])];

  async function start({ run, done, failed }: Action): Promise<void> {
    setMessage("");
    try {
      await run(card);
      setMessage(done);
    } catch {
      setMessage(failed);
    }
  }

  return (
    <>
      <SharePreview card={card} />
      <div className="share-actions">
        <button type="button" className="share-action share-action-main" onClick={() => void start(DOWNLOAD)}>
          {DOWNLOAD.label}
        </button>
        {others.map((action) => (
          <button key={action.label} type="button" className="share-action" onClick={() => void start(action)}>
            {action.label}
          </button>
        ))}
      </div>
      <p className="share-message" role="status">
        {message}
      </p>
    </>
  );
}

function SharePreview({ card }: { card: ShareCard }): ReactElement {
  return (
    <section className="share-card" aria-label="Share card preview">
      <div className="share-head">
        <h2>{SHARE_TITLE}</h2>
        {card.date ? <p className="share-date">{card.date}</p> : null}
      </div>
      {card.picks.map(({ player, text, edge }, index) => (
        <div key={index} className="share-pick">
          <div className="share-who">
            <p className="share-player">{player}</p>
            {text ? <p className="share-text">{text}</p> : null}
          </div>
          {edge ? (
            <div className="share-edge">
              <p>{edge}</p>
              <p className="share-text">Edge</p>
            </div>
          ) : null}
        </div>
      ))}
      <p className="share-foot">{SHARE_FOOTER}</p>
    </section>
  );
}
