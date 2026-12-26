import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactElement } from "react";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { SLIP_STORAGE_KEY, SlipProvider, useSlip, type SlipItem } from "../src/lib/slip";

const drew: SlipItem = { propId: "g-1-pts", label: "Drew Lane points", lean: "Over", line: 27.5 };
const blake: SlipItem = { propId: "g-2-ast", label: "Blake Rowan assists" };
const casey: SlipItem = { propId: "g-3-pts", label: "Casey North points" };

function Slip(): ReactElement {
  const slip = useSlip();
  return (
    <>
      <p data-testid="labels">{slip.ready ? slip.items.map(({ label }) => label).join(", ") : "loading"}</p>
      <p data-testid="found">{slip.find("g-1-pts-1h")?.label ?? "not saved"}</p>
      <button onClick={() => slip.save(blake)}>save Blake</button>
      <button onClick={() => slip.save({ ...drew, lean: "Under" })}>save Drew</button>
      <button onClick={() => slip.remove("g-1-pts-1h")}>remove Drew</button>
      <button onClick={slip.clear}>clear</button>
    </>
  );
}

function store(...items: SlipItem[]): void {
  window.localStorage.setItem(SLIP_STORAGE_KEY, JSON.stringify(items));
}

function stored(): SlipItem[] {
  return JSON.parse(window.localStorage.getItem(SLIP_STORAGE_KEY) ?? "null") as SlipItem[];
}

function labels(): string | null {
  return screen.getByTestId("labels").textContent;
}

function renderSlip(): void {
  render(
    <SlipProvider>
      <Slip />
    </SlipProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("the saved slip", () => {
  it("finds, replaces, and removes a pick by any snapshot of its prop", async () => {
    const user = userEvent.setup();
    store(drew, casey);
    renderSlip();
    expect(screen.getByTestId("found").textContent).toBe("Drew Lane points");
    await user.click(screen.getByRole("button", { name: "save Drew" }));
    expect(stored()).toEqual([{ ...drew, lean: "Under" }, casey]);
    await user.click(screen.getByRole("button", { name: "remove Drew" }));
    expect(stored()).toEqual([casey]);
    expect(screen.getByTestId("found").textContent).toBe("not saved");
    await user.click(screen.getByRole("button", { name: "clear" }));
    expect(stored()).toEqual([]);
  });

  it("keeps a pick that another tab saved in the meantime", async () => {
    const user = userEvent.setup();
    store(drew);
    renderSlip();
    store(drew, casey);
    await user.click(screen.getByRole("button", { name: "save Blake" }));
    expect(stored()).toEqual([drew, casey, blake]);
    expect(labels()).toBe("Drew Lane points, Casey North points, Blake Rowan assists");
  });

  it.each(["storage", "pageshow"])("shows what another page saved after a %s event", (event) => {
    store(drew);
    renderSlip();
    store(drew, casey);
    act(() => void window.dispatchEvent(new Event(event)));
    expect(labels()).toBe("Drew Lane points, Casey North points");
  });

  it("still works for this visit when the browser blocks storage", async () => {
    const user = userEvent.setup();
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("blocked", "SecurityError");
    });
    renderSlip();
    expect(labels()).toBe("");
    await user.click(screen.getByRole("button", { name: "save Blake" }));
    expect(labels()).toBe("Blake Rowan assists");
    await user.click(screen.getByRole("button", { name: "clear" }));
    expect(labels()).toBe("");
  });

  it("is not ready in the exported HTML", () => {
    store(drew);
    const html = renderToString(
      <SlipProvider>
        <Slip />
      </SlipProvider>,
    );
    expect(html).toContain("loading");
    expect(html).not.toContain("Drew Lane");
  });
});
