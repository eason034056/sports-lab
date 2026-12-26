export const SHARE_TITLE = "My NBA Picks";
export const SHARE_FOOTER = "sports-lab · for research only";
export const SHARE_FILE_NAME = "my-nba-picks.png";

const PNG = "image/png";

export type SharePick = { player: string; text: string | null; edge: string | null };

export type ShareCard = { date: string | null; picks: readonly SharePick[] };

/** The card is laid out like its preview in slip.css, then drawn 1080px wide. */
const WIDTH = 360;
const SCALE = 3;
const PADDING = 22;
const GAP = 14;
const HEADER_HEIGHT = 22;
const PICK_HEIGHT = 55;
const FOOTER_HEIGHT = 13;
const EDGE_WIDTH = 60;

const COLORS = {
  background: "#3E0F8D",
  text: "#FFFFFF",
  accent: "#E4DA72",
  soft: "#D9CEF0",
  footer: "#BFAEE3",
  rule: "rgba(255, 255, 255, 0.16)",
};

const FONTS = {
  title: '700 18px "Instrument Sans"',
  date: '600 11px "JetBrains Mono"',
  player: '700 14px "Instrument Sans"',
  text: '400 12px "Instrument Sans"',
  edge: '700 16px "JetBrains Mono"',
  edgeLabel: '500 11px "Instrument Sans"',
  footer: '500 10px "JetBrains Mono"',
};

function cardHeight(pickCount: number): number {
  return PADDING + HEADER_HEIGHT + pickCount * (GAP + PICK_HEIGHT) + GAP + FOOTER_HEIGHT + PADDING;
}

function drawCard(context: CanvasRenderingContext2D, card: ShareCard): void {
  const right = WIDTH - PADDING;
  const height = cardHeight(card.picks.length);

  function write(text: string, font: keyof typeof FONTS, color: string, y: number, align: "left" | "right" = "left"): void {
    context.font = FONTS[font];
    context.fillStyle = color;
    context.textAlign = align;
    context.fillText(text, align === "left" ? PADDING : right, y, WIDTH - 2 * PADDING - (align === "left" ? EDGE_WIDTH : 0));
  }

  /** Kerning squeezes "27.5" until it reads as 275. Text drawn in separate pieces is not kerned. */
  function writePick(text: string, y: number): void {
    context.font = FONTS.text;
    context.fillStyle = COLORS.soft;
    context.textAlign = "left";
    let left = PADDING;
    for (const piece of text.split(/(\.)/)) {
      context.fillText(piece, left, y);
      left += context.measureText(piece).width;
    }
  }

  context.textBaseline = "middle";
  context.fillStyle = COLORS.background;
  context.fillRect(0, 0, WIDTH, height);
  write(SHARE_TITLE, "title", COLORS.text, PADDING + HEADER_HEIGHT / 2);
  if (card.date) {
    write(card.date, "date", COLORS.accent, PADDING + HEADER_HEIGHT / 2, "right");
  }
  card.picks.forEach((pick, index) => {
    const top = PADDING + HEADER_HEIGHT + GAP + index * (PICK_HEIGHT + GAP);
    context.fillStyle = COLORS.rule;
    context.fillRect(PADDING, top, WIDTH - 2 * PADDING, 1);
    write(pick.player, "player", COLORS.text, top + 19.5);
    if (pick.text) {
      writePick(pick.text, top + 37.5);
    }
    if (pick.edge) {
      write(pick.edge, "edge", COLORS.accent, top + 19.5, "right");
      write("Edge", "edgeLabel", COLORS.soft, top + 37.5, "right");
    }
  });
  write(SHARE_FOOTER, "footer", COLORS.footer, height - PADDING - FOOTER_HEIGHT / 2);
}

/** A canvas does not wait for web fonts. A font that fails to load falls back, as it does on the page. */
async function drawImage(card: ShareCard): Promise<File> {
  await Promise.allSettled(Object.values(FONTS).map((font) => document.fonts.load(font)));
  const canvas = document.createElement("canvas");
  canvas.width = WIDTH * SCALE;
  canvas.height = cardHeight(card.picks.length) * SCALE;
  const context = canvas.getContext("2d");
  if (!context) {
    throw new Error("this browser has no canvas");
  }
  context.scale(SCALE, SCALE);
  drawCard(context, card);
  // Chrome encodes toBlob when it is idle, which can take seconds on a busy phone. This encodes now.
  const [, base64] = canvas.toDataURL(PNG).split(",");
  if (!base64) {
    throw new Error("this browser could not encode the image");
  }
  return new File([Uint8Array.from(atob(base64), (byte) => byte.charCodeAt(0))], SHARE_FILE_NAME, { type: PNG });
}

export async function downloadImage(card: ShareCard): Promise<void> {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await drawImage(card));
  link.download = SHARE_FILE_NAME;
  link.click();
  // Safari still reads the file after the click returns.
  setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
}

export function canCopyImage(): boolean {
  return "clipboard" in navigator && "ClipboardItem" in window;
}

/** Safari only allows a copy that starts during the click, so the clipboard gets the image as a promise. */
export async function copyImage(card: ShareCard): Promise<void> {
  await navigator.clipboard.write([new ClipboardItem({ [PNG]: drawImage(card) })]);
}

export function canShareImage(): boolean {
  return "canShare" in navigator && navigator.canShare({ files: [new File([], SHARE_FILE_NAME, { type: PNG })] });
}

export async function shareImage(card: ShareCard): Promise<void> {
  try {
    await navigator.share({ files: [await drawImage(card)] });
  } catch (error) {
    const closed = error instanceof DOMException && error.name === "AbortError";
    if (!closed) {
      throw error;
    }
  }
}
