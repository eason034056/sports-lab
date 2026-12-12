import { vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
  useSearchParams: () => new URLSearchParams("gameId=syn-den-min"),
  useRouter: () => ({ push: () => undefined }),
}));
