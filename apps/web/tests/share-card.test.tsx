import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { SharePanel } from "../src/components/share-panel";
import { SHARE_FILE_NAME, SHARE_FOOTER, SHARE_TITLE, type ShareCard } from "../src/lib/share-card";

const CARD: ShareCard = {
  date: "NOV 10",
  picks: [
    { player: "Casey North", text: "Over 26.5 points", edge: "+4.5" },
    { player: "Drew Lane", text: "Under 27.5 points", edge: null },
    { player: "Jordan Hale threes", text: null, edge: null },
  ],
};

const PNG = "image/png";

let drawn: { text: string; left: number }[];
let downloads: { name: string; href: string }[];
let clipboard: { [type: string]: Promise<Blob> }[];
let shared: File[];

function button(name: string): HTMLElement {
  return screen.getByRole("button", { name });
}

function drawnText(): string[] {
  return drawn.map(({ text }) => text);
}

function status(): string | null {
  return screen.getByRole("status").textContent;
}

/** jsdom's Blob has no text(). */
function readText(blob: Blob): Promise<unknown> {
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.readAsText(blob);
  });
}

function stubBrowser({ encode = (type = "") => `data:${type};base64,${btoa(`a ${type}`)}`, share = async () => undefined } = {}): void {
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
    () =>
      new Proxy({} as Record<string | symbol, unknown>, {
        get: (target, key) => {
          switch (key) {
            case "fillText":
              return (text: string, left: number) => drawn.push({ text, left });
            case "measureText":
              return (text: string) => ({ width: text.length });
            default:
              return target[key] ?? (() => undefined);
          }
        },
      }) as unknown as CanvasRenderingContext2D,
  );
  vi.spyOn(HTMLCanvasElement.prototype, "toDataURL").mockImplementation(encode);
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    downloads.push({ name: this.download, href: this.href });
  });
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:card", revokeObjectURL: () => undefined }));
  vi.stubGlobal(
    "ClipboardItem",
    class {
      constructor(items: { [type: string]: Promise<Blob> }) {
        clipboard.push(items);
      }
    },
  );
  vi.stubGlobal(
    "navigator",
    Object.create(navigator, {
      clipboard: { value: { write: async () => undefined } },
      canShare: { value: () => true },
      share: {
        value: async ({ files }: { files: File[] }) => {
          await share();
          shared.push(...files);
        },
      },
    }),
  );
}

beforeEach(() => {
  drawn = [];
  downloads = [];
  clipboard = [];
  shared = [];
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("the share card image", () => {
  it("downloads with the same text as the preview", async () => {
    const user = userEvent.setup();
    stubBrowser();
    render(<SharePanel card={CARD} />);
    await user.click(button("Download PNG"));
    expect(downloads).toEqual([{ name: SHARE_FILE_NAME, href: "blob:card" }]);
    expect(status()).toBe("Image downloaded.");
    expect(drawnText()).toEqual([
      SHARE_TITLE,
      "NOV 10",
      "Casey North",
      "Over 26",
      ".",
      "5 points",
      "+4.5",
      "Edge",
      "Drew Lane",
      "Under 27",
      ".",
      "5 points",
      "Jordan Hale threes",
      SHARE_FOOTER,
    ]);
    expect(screen.getByRole("region", { name: "Share card preview" }).textContent).toBe(drawnText().join(""));
  });

  it("keeps the decimal point apart from the digits beside it", async () => {
    const user = userEvent.setup();
    stubBrowser();
    render(<SharePanel card={{ date: null, picks: [{ player: "Casey North", text: "Over 26.5 points", edge: null }] }} />);
    await user.click(button("Download PNG"));
    const [, player, whole, point, rest] = drawn;
    const start = player?.left ?? NaN;
    expect([whole, point, rest]).toEqual([
      { text: "Over 26", left: start },
      { text: ".", left: start + "Over 26".length },
      { text: "5 points", left: start + "Over 26.".length },
    ]);
  });

  it("leaves the date out when there is none", async () => {
    const user = userEvent.setup();
    stubBrowser();
    render(<SharePanel card={{ date: null, picks: [] }} />);
    await user.click(button("Download PNG"));
    expect(drawnText()).toEqual([SHARE_TITLE, SHARE_FOOTER]);
    expect(document.querySelector(".share-date")).toBeNull();
  });

  it("waits for the fonts before it draws", async () => {
    const user = userEvent.setup();
    stubBrowser();
    let finish: () => void = () => undefined;
    const fonts = new Promise<void>((resolve) => (finish = resolve));
    vi.spyOn(document.fonts, "load").mockImplementation(async (font) => {
      await fonts;
      if (font.includes("Mono")) {
        throw new DOMException("offline", "NetworkError");
      }
      return [];
    });
    render(<SharePanel card={CARD} />);
    await user.click(button("Download PNG"));
    expect(drawn).toEqual([]);
    finish();
    await waitFor(() => expect(status()).toBe("Image downloaded."));
    expect(drawnText()).toContain("Casey North");
  });

  it("copies the image to the clipboard", async () => {
    const user = userEvent.setup();
    stubBrowser();
    render(<SharePanel card={CARD} />);
    await user.click(button("Copy image"));
    const image = (await clipboard[0]?.[PNG]) ?? new Blob();
    expect([image.type, await readText(image)]).toEqual([PNG, `a ${PNG}`]);
    expect(status()).toBe("Image copied.");
  });

  it("hands the image to the share sheet, which confirms on its own", async () => {
    const user = userEvent.setup();
    stubBrowser();
    render(<SharePanel card={CARD} />);
    await user.click(button("Share"));
    expect(shared.map(({ name, type }) => [name, type])).toEqual([[SHARE_FILE_NAME, PNG]]);
    expect(status()).toBe("");
  });

  it("says nothing when the visitor closes the share sheet", async () => {
    const user = userEvent.setup();
    stubBrowser({
      share: async () => {
        throw new DOMException("closed", "AbortError");
      },
    });
    render(<SharePanel card={CARD} />);
    await user.click(button("Share"));
    expect(status()).toBe("");
  });

  it("offers the download when sharing fails", async () => {
    const user = userEvent.setup();
    stubBrowser({
      share: async () => {
        throw new DOMException("no", "NotAllowedError");
      },
    });
    render(<SharePanel card={CARD} />);
    await user.click(button("Share"));
    expect(status()).toBe("The image couldn't be shared. Try Download PNG.");
  });

  it("offers the download when copying fails", async () => {
    const user = userEvent.setup();
    stubBrowser();
    vi.spyOn(navigator.clipboard, "write").mockRejectedValue(new DOMException("no", "NotAllowedError"));
    render(<SharePanel card={CARD} />);
    await user.click(button("Copy image"));
    expect(status()).toBe("The image couldn't be copied. Try Download PNG.");
  });

  it("says so when the browser cannot draw it", async () => {
    const user = userEvent.setup();
    stubBrowser({ encode: () => "data:," });
    render(<SharePanel card={CARD} />);
    await user.click(button("Download PNG"));
    expect(downloads).toEqual([]);
    expect(status()).toBe("This browser couldn't make the image.");
  });

  it("clears an old message when the next try starts", async () => {
    const user = userEvent.setup();
    stubBrowser({ share: () => new Promise(() => undefined) });
    render(<SharePanel card={CARD} />);
    await user.click(button("Download PNG"));
    await user.click(button("Share"));
    expect(status()).toBe("");
  });
});
