// Talks to the server. Every failure becomes an Error whose message can be shown to the user as it is.

async function open(path, body, accept = "application/json") {
  const options = { headers: { Accept: accept } };
  if (body) {
    options.method = "POST";
    options.body = JSON.stringify(body);
    options.headers["Content-Type"] = "application/json";
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw Object.assign(new Error("Pakka cannot be reached. Check the connection."), { offline: true });
  }
  if (response.ok) return response;
  const problem = await response.json().catch(() => ({}));
  throw Object.assign(new Error(problem.error ?? "Something went wrong on the server."), { status: response.status });
}

export const get = async (path) => (await open(path)).json();
export const post = async (path, body = {}) => (await open(path, body)).json();
export const casePath = (id, action = "") => `/api/cases/${encodeURIComponent(id)}${action && `/${action}`}`;

/** Send one event and read the reply while it is still being spoken: one JSON object per line. */
export async function* stream(path, body) {
  const response = await open(path, body, "application/x-ndjson");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let rest = "";
  for (;;) {
    const { value, done } = await reader.read().catch(() => {
      throw new Error("The reply stopped halfway.");
    });
    const lines = (rest + (value ?? "")).split("\n");
    rest = done ? "" : lines.pop();
    for (const line of lines) if (line.trim()) yield JSON.parse(line);
    if (done) return;
  }
}
