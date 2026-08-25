(function exposeCreatorScoutApi(global) {
  "use strict";

  class ApiError extends Error {
    constructor(status, payload, fallbackMessage) {
      super(payload?.detail || fallbackMessage || `HTTP ${status}`);
      this.name = "ApiError";
      this.status = status;
      this.payload = payload;
    }
  }

  async function request(path, options = {}) {
    const headers = {...(options.headers || {})};
    if (options.code) headers["X-Access-Code"] = options.code;
    if (options.idempotencyKey) headers["Idempotency-Key"] = options.idempotencyKey;
    if (options.body !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch(path, {
      method: options.method || "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
    let payload = {};
    try {
      payload = await response.json();
    } catch (_error) {
      // The public error remains stable even if a reverse proxy returns HTML.
    }
    if (!response.ok) {
      throw new ApiError(response.status, payload, options.fallbackMessage);
    }
    return payload;
  }

  global.CreatorScoutApi = Object.freeze({ApiError, request});
})(globalThis);
