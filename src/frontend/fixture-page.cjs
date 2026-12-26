// Only the v2 API reaches the disposable loopback backend. Block all external resources.
const { join } = require("node:path");

module.exports = async (page, url) => {
  const assets = new Set(["/", "/app.css", "/api-client.js", "/workspace.js", "/app.js"]);
  await page.route("**/*", (route) => {
    const request = new URL(route.request().url());
    if (request.origin !== url.origin) return route.abort();
    if (request.pathname.startsWith("/api/v2/")) return route.continue();
    if (!assets.has(request.pathname)) return route.abort();
    const name = request.pathname === "/" ? "index.html" : request.pathname;
    return route.fulfill({ path: join(__dirname, "public", name) });
  });
};
