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

beforeEach(() => {
  window.localStorage.clear();
});
