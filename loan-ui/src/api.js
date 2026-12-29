// Thin client for origination-svc. Errors are thrown with the server's message, never swallowed.
async function request(path, options) {
  const res = await fetch(`/api${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail ?? body);
    throw new Error(`${res.status}: ${detail}`);
  }
  return body;
}

export const submitApplication = (payload) =>
  request('/applications', { method: 'POST', body: JSON.stringify(payload) });

export const getApplication = (id) => request(`/applications/${encodeURIComponent(id)}`);
