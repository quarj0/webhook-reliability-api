// Test-process preload only: the real Google callback route runs against a
// hermetic OAuth exchange, not the external identity provider. All normal
// localhost fetches still use the original implementation.
const actualFetch = globalThis.fetch;
globalThis.fetch = function (input, init) {
  const url = typeof input === 'string' || input instanceof URL ? String(input) : input.url;
  if (url === 'https://oauth2.googleapis.com/token') {
    return Promise.resolve(new Response(JSON.stringify({ id_token: 'fixture-only-id-token' }), {
      status: 200, headers: { 'Content-Type': 'application/json' },
    }));
  }
  if (typeof url === 'string' && /^https?:\/\//.test(url)) {
    const { hostname } = new URL(url);
    if (hostname !== '127.0.0.1' && hostname !== 'localhost')
      throw new Error('External HTTP disabled in the login metadata fixture');
  }
  return actualFetch(input, init);
};
