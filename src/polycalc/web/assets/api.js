// Cliente HTTP mínimo para a API do PolyCalc.

export class ApiError extends Error {
  constructor(message, status, payload) {
    super(message);
    this.status = status;
    this.payload = payload;
  }
}

async function request(method, url, body, isForm = false) {
  const opts = { method, headers: {} };
  if (body !== undefined) {
    if (isForm) {
      opts.body = body;
    } else {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
  }
  const res = await fetch(url, opts);
  if (res.status === 204) return null;
  let data = null;
  const text = await res.text();
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    let message = `Erro ${res.status}`;
    if (data && data.error && data.error.message) message = data.error.message;
    else if (data && data.detail) {
      message = Array.isArray(data.detail)
        ? data.detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ")
        : String(data.detail);
    }
    // E11-S01: sessão ausente ou expirada em qualquer chamada leva de volta à tela de Entrada.
    if (res.status === 401 && !url.startsWith("/api/auth/")) {
      window.dispatchEvent(new CustomEvent("polycalc:unauthorized", { detail: data?.error?.code || "AUTH_REQUIRED" }));
    }
    throw new ApiError(message, res.status, data);
  }
  return data;
}

export const api = {
  get: (url) => request("GET", url),
  post: (url, body) => request("POST", url, body),
  patch: (url, body) => request("PATCH", url, body),
  put: (url, body) => request("PUT", url, body),
  del: (url) => request("DELETE", url),
  form: (url, formData) => request("POST", url, formData, true),
};
