import { readFileSync } from "node:fs";
import path from "node:path";

const app = path.join(import.meta.dirname, "..", "src", "app");

/** Every stylesheet the site loads, in cascade order. */
export function siteStyles(): string {
  const entry = readFileSync(path.join(app, "globals.css"), "utf8");
  const files = [...entry.matchAll(/@import "(.+?)";/g)].flatMap((match) => match[1] ?? []);
  return files.map((file) => readFileSync(path.join(app, file), "utf8")).join("\n");
}
