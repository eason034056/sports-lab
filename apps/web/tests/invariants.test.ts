import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { describe, expect, it } from "vitest";

function readTree(dir: string): string {
  const parts: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    if (statSync(full).isDirectory()) {
      parts.push(readTree(full));
      continue;
    }
    if (full.endsWith(".ts") || full.endsWith(".tsx") || full.endsWith(".css")) {
      parts.push(readFileSync(full, "utf8"));
    }
  }
  return parts.join("\n");
}

describe("v2 omissions", () => {
  it("keeps agent, probability, and opponent rank out of the app source", () => {
    const source = readTree(path.join(import.meta.dirname, "..", "src"));
    expect(source.toLowerCase()).not.toContain("p_over");
    expect(source.toLowerCase()).not.toContain("ask the agent");
    expect(source.toLowerCase()).not.toContain("ask agent");
    expect(source.toLowerCase()).not.toContain("opponent defense");
    expect(source.toLowerCase()).not.toContain("opponent rank");
    expect(source).not.toContain("Def #");
    expect(source).not.toMatch(/\bAgent\b/);
  });
});

describe("sample data stays out of production", () => {
  it("only loads the fixtures on demand, from the public loader", () => {
    const src = path.join(import.meta.dirname, "..", "src");
    const importers = readdirSync(src, { recursive: true, encoding: "utf8" })
      .filter((file) => /\.tsx?$/.test(file) && !file.includes("__tests__"))
      .filter((file) => readFileSync(path.join(src, file), "utf8").includes("synthetic-fixtures"));
    expect(importers).toEqual([path.join("lib", "load-public.ts")]);
    expect(readFileSync(path.join(src, "lib", "load-public.ts"), "utf8")).not.toMatch(/from "\.\/synthetic-fixtures"/);
  });
});
