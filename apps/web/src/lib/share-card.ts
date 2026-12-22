import type { SharePick } from "./slip-view";

export const SHARE_TITLE = "My NBA Picks";
export const SHARE_FOOTER = "sports-lab · for research only";
export const SHARE_FILE_NAME = "my-nba-picks.png";

export type ShareCardModel = {
  dateLabel: string;
  picks: readonly SharePick[];
};

const CARD_WIDTH = 720;
const ROW_HEIGHT = 78;

export function shareCardHeight(pickCount: number): number {
  return 168 + pickCount * ROW_HEIGHT + 72;
}

export function paintShareCard(context: CanvasRenderingContext2D, model: ShareCardModel): void {
  const width = CARD_WIDTH;
  const height = shareCardHeight(model.picks.length);
  context.fillStyle = "#3E0F8D";
  context.fillRect(0, 0, width, height);
  context.textBaseline = "top";
  context.textAlign = "left";
  context.fillStyle = "#FFFFFF";
  context.font = "700 36px Instrument Sans, sans-serif";
  context.fillText(SHARE_TITLE, 36, 36);
  context.fillStyle = "#E4DA72";
  context.font = "700 16px JetBrains Mono, monospace";
  context.fillText(model.dateLabel, 36, 86);
  model.picks.forEach((pick, index) => {
    const top = 148 + index * ROW_HEIGHT;
    context.textAlign = "left";
    context.fillStyle = "#FFFFFF";
    context.font = "700 22px Instrument Sans, sans-serif";
    context.fillText(pick.player, 36, top);
    context.fillStyle = "#E6DDF6";
    context.font = "500 15px Instrument Sans, sans-serif";
    context.fillText(pick.detail, 36, top + 32);
    context.textAlign = "right";
    context.fillStyle = "#E4DA72";
    context.font = "700 16px JetBrains Mono, monospace";
    context.fillText(pick.stat, width - 36, top + 8);
  });
  context.textAlign = "left";
  context.fillStyle = "#D9CEF0";
  context.font = "500 13px Instrument Sans, sans-serif";
  context.fillText(SHARE_FOOTER, 36, height - 48);
}

export function downloadSharePng(model: ShareCardModel): "saved" | "failed" {
  if (typeof document === "undefined") {
    return "failed";
  }
  const width = CARD_WIDTH;
  const height = shareCardHeight(model.picks.length);
  const scale = Math.min(window.devicePixelRatio || 1, 2);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const context = canvas.getContext("2d");
  if (!context) {
    return "failed";
  }
  context.scale(scale, scale);
  paintShareCard(context, model);
  let href: string;
  try {
    href = canvas.toDataURL("image/png");
  } catch {
    return "failed";
  }
  if (!href.startsWith("data:image/png")) {
    return "failed";
  }
  const link = document.createElement("a");
  link.href = href;
  link.download = SHARE_FILE_NAME;
  document.body.append(link);
  link.click();
  link.remove();
  return "saved";
}
