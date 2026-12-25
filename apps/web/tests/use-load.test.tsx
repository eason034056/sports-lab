import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { useLoad } from "../src/lib/use-load";

type View = { kind: "ready"; value: string };

afterEach(() => {
  cleanup();
});

describe("useLoad", () => {
  it("ends in an error when loading fails in a way nobody planned for", async () => {
    const load = (): Promise<View> => Promise.reject(new Error("unplanned"));
    const { result } = renderHook(() => useLoad(load));
    expect(result.current.view.kind).toBe("loading");
    await waitFor(() => expect(result.current.view.kind).toBe("invalid"));
  });

  it("drops a slow answer to an earlier question", async () => {
    const answers = new Map<string, (view: View) => void>();
    const loaderFor = (name: string) => () =>
      new Promise<View>((resolve) => {
        answers.set(name, resolve);
      });
    const { result, rerender } = renderHook(({ load }) => useLoad(load), {
      initialProps: { load: loaderFor("first") },
    });
    rerender({ load: loaderFor("second") });
    await act(async () => answers.get("second")?.({ kind: "ready", value: "second" }));
    await act(async () => answers.get("first")?.({ kind: "ready", value: "first" }));
    expect(result.current.view).toEqual({ kind: "ready", value: "second" });
  });
});
