// The front door. Cloudflare serves the page itself; this passes /api/* on to our server with the shared key,
// which only the Worker, the voice agent and the server know. It never reaches a browser.

const MAX_BODY = 8 * 1024; // bytes
const PATIENCE = 60_000; // milliseconds

export default {
  async fetch(request, env) {
    const { pathname, search } = new URL(request.url);
    if (!pathname.startsWith('/api/')) return refuse(404, 'There is nothing at this address.');
    if (!['GET', 'POST'].includes(request.method)) return refuse(405, 'Only GET and POST work here.');

    const visitor = request.headers.get('CF-Connecting-IP') || 'unknown';
    const { success } = await env.VISITOR_LIMIT.limit({ key: visitor });
    if (!success) return refuse(429, 'Too many requests. Please wait a minute.');

    const body = request.body && (await readSmall(request.body));
    if (body === undefined) return refuse(413, 'That message is too long.');

    // A fresh set of headers, so nothing else a visitor sends (such as their own X-Pakka-Key) gets through.
    const headers = { 'X-Pakka-Key': env.API_KEY };
    for (const name of ['Accept', 'Content-Type']) {
      if (request.headers.has(name)) headers[name] = request.headers.get(name);
    }
    try {
      const address = new URL(env.API_ORIGIN);
      address.pathname = pathname;
      address.search = search;
      const signal = AbortSignal.timeout(PATIENCE);
      const answer = await fetch(address, { method: request.method, headers, body, redirect: 'manual', signal });
      return new Response(answer.body, { // the stream itself, so each line arrives as it is spoken
        status: answer.status,
        headers: {
          'Content-Type': answer.headers.get('Content-Type') || 'application/json',
          'Cache-Control': 'no-store, no-transform',
        },
      });
    } catch (error) {
      console.log(`The server did not answer: ${error.message}`);
      return refuse(502, 'Our server does not answer. Please try again in a minute.');
    }
  },
};

// The whole body, or undefined as soon as it is longer than MAX_BODY.
async function readSmall(stream) {
  const parts = [];
  let size = 0;
  for await (const part of stream) {
    size += part.byteLength;
    if (size > MAX_BODY) return undefined;
    parts.push(part);
  }
  return new Blob(parts).arrayBuffer();
}

const refuse = (status, error) => Response.json({ error }, { status });
