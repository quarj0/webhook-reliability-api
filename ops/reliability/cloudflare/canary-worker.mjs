// Isolated alert drill: never changes the API, queue, DB or signed receiver.
export default {
  async fetch(request) {
    const path = new URL(request.url).pathname;
    if (!["GET", "HEAD"].includes(request.method)) return new Response(null, { status: 405 });
    if (!["/health", "/fail"].includes(path)) return new Response(null, { status: 404 });
    return new Response(request.method === "HEAD" ? null : JSON.stringify({ status: path === "/health" ? "ok" : "simulated_failure" }), {
      status: path === "/health" ? 200 : 503,
      headers: { "Content-Type": "application/json", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" },
    });
  },
};
