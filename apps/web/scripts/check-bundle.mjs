import { readdirSync, readFileSync, statSync } from "node:fs";
import path from "node:path";

const MARKER = "syn-bos-nyk";
const web = path.join(import.meta.dirname, "..");
const out = path.join(web, "out");

if (!readFileSync(path.join(web, "src", "lib", "synthetic-fixtures.ts"), "utf8").includes(MARKER)) {
  throw new Error(`the sample fixtures no longer contain "${MARKER}", so this check proves nothing`);
}

if (process.env.NEXT_PUBLIC_SAMPLE_DATA === "1") {
  console.log("Sample build: fixtures are included on purpose.");
} else {
  const leaked = readdirSync(out, { recursive: true, encoding: "utf8" }).filter((file) => {
    const full = path.join(out, file);
    return statSync(full).isFile() && readFileSync(full, "utf8").includes(MARKER);
  });
  if (leaked.length > 0) {
    console.error(`Sample fixtures leaked into the production build:\n${leaked.join("\n")}`);
    process.exit(1);
  }
  console.log("No sample fixtures in the production build.");
}
