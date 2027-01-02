// Child-process-only synthetic backend transport. The canonical Production URL must
// pass the real product origin guard; no request actually leaves loopback.
const upstream = new URL(process.env.HOOKSTRIDE_LOCAL_PREVIEW_FIXTURE_ORIGIN);
if (upstream.protocol !== "http:" || upstream.hostname !== "127.0.0.1") throw Error("Fixture must remain on loopback");
const realFetch = globalThis.fetch;
globalThis.fetch = (input, init) => {
  const url = new URL(input instanceof Request ? input.url : input);
  if (url.origin === "https://api.hookstride.com")
    return realFetch(new URL(url.pathname + url.search, upstream), init);
  if (url.hostname === "127.0.0.1") return realFetch(input, init);
  throw Error("Local preview fixture refused external fetch");
};
