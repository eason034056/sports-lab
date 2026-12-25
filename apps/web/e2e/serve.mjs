import { createReadStream, statSync } from "node:fs";
import { createServer } from "node:http";
import path from "node:path";

const TYPES = {
  ".css": "text/css",
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript",
  ".svg": "image/svg+xml",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
};

const out = path.join(import.meta.dirname, "..", "out");
if (!statSync(path.join(out, "index.html"), { throwIfNoEntry: false })) {
  throw new Error("apps/web/out is missing. Run `pnpm --dir apps/web build` first.");
}

createServer((request, response) => {
  const { pathname } = new URL(request.url ?? "/", "http://localhost");
  const wanted = path.join(out, decodeURIComponent(pathname));
  const file = pathname.endsWith("/") ? path.join(wanted, "index.html") : wanted;
  if (!file.startsWith(out + path.sep) || !statSync(file, { throwIfNoEntry: false })?.isFile()) {
    response.writeHead(404).end();
    return;
  }
  response.writeHead(200, { "content-type": TYPES[path.extname(file)] ?? "application/octet-stream" });
  createReadStream(file).pipe(response);
}).listen(Number(process.argv[2]), "127.0.0.1");
