import http from "node:http";
import https from "node:https";
import { readFileSync } from "node:fs";

// Test-only HTTPS loopback proxy. Never expose these listeners on a public interface.
// Usage: node scripts/https-loopback-proxy.mjs <tlsPort> <plainHttpPort>
const [tlsPortRaw, plainPortRaw] = process.argv.slice(2);
const tlsPort = Number(tlsPortRaw);
const plainPort = Number(plainPortRaw);
if (
  !Number.isInteger(tlsPort) || tlsPort < 1 || tlsPort > 65535 ||
  !Number.isInteger(plainPort) || plainPort < 1 || plainPort > 65535 ||
  !process.env.HOOKSTRIDE_CI_TLS_CERT || !process.env.HOOKSTRIDE_CI_TLS_KEY
) {
  throw new Error("Provide both loopback ports and HOOKSTRIDE_CI_TLS_CERT/KEY");
}
const tls = {
  cert: readFileSync(process.env.HOOKSTRIDE_CI_TLS_CERT),
  key: readFileSync(process.env.HOOKSTRIDE_CI_TLS_KEY),
};
const simulatedHistoryOutages = new Set();
const server = https.createServer(tls, (request, response) => {
  const url = new URL(request.url ?? "/", "https://localhost");
  if (plainPort === 8765 && url.pathname.endsWith("/events/") &&
      url.searchParams.get("q") === "history-outage-fixture" &&
      !simulatedHistoryOutages.has(url.pathname)) {
    simulatedHistoryOutages.add(url.pathname);
    response.writeHead(503).end();
    return;
  }
  const upstream = http.request({
    hostname: "127.0.0.1",
    port: plainPort,
    method: request.method,
    path: request.url,
    headers: {
      ...request.headers,
      // Preserve browser-visible Host for frontend same-origin validation,
      // while Django sees its known internal HTTP host.
      host: plainPort === 8765 ? "127.0.0.1:8765" : request.headers.host,
    },
  }, upstreamResponse => {
    response.writeHead(upstreamResponse.statusCode ?? 502, upstreamResponse.headers);
    upstreamResponse.pipe(response);
  });
  upstream.on("error", () => {
    if (!response.headersSent) response.writeHead(502);
    response.end();
  });
  request.pipe(upstream);
});
server.listen(tlsPort, "127.0.0.1");
