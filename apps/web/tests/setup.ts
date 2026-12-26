import { beforeEach, vi } from "vitest";

vi.mock("next/navigation", () => {
  const navigationState = {
    pathname: "/",
    search: "gameId=syn-den-min",
  };
  return {
    navigationState,
    usePathname: () => navigationState.pathname,
    useSearchParams: () => new URLSearchParams(navigationState.search),
    useRouter: () => ({
      push: () => undefined,
      replace: () => undefined,
    }),
  };
});

// jsdom has no layout, so every test starts on a screen that matches no media query.
window.matchMedia = (query: string) =>
  Object.assign(new EventTarget(), {
    media: query,
    matches: false,
    onchange: null,
    addListener: () => undefined,
    removeListener: () => undefined,
  });

// jsdom loads no fonts either.
Object.defineProperty(document, "fonts", { value: { ready: Promise.resolve(), load: async () => [] } });

// jsdom knows <dialog> but cannot open or close one.
HTMLDialogElement.prototype.showModal = function showModal() {
  this.open = true;
};
HTMLDialogElement.prototype.close = function close() {
  if (this.open) {
    this.open = false;
    this.dispatchEvent(new Event("close"));
  }
};

beforeEach(() => {
  window.localStorage.clear();
});
