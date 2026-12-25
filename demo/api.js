// Talks to the real backend (src/api). mock.js offers the same functions with
// sample data, so app.js doesn't know or care which one it is using.

class ApiError extends Error {
  constructor(status, error) {
    super(error?.message || "Something went wrong.");
    this.status = status;
    this.code = error?.code || "NETWORK_ERROR";
    this.details = error?.details || null;
  }
}

function liveApi(base, getToken) {
  const headers = () => ({ Authorization: `Bearer ${getToken()}` });

  async function send(path, options) {
    let response;
    try {
      response = await fetch(base + path, options);
    } catch {
      throw new ApiError(0, { message: "Can't reach the server. Check that the backend is running, then try again." });
    }
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      throw new ApiError(response.status, body?.error);
    }
    return response;
  }

  return {
    async request(method, path, body) {
      const response = await send(path, {
        method,
        headers: { ...headers(), ...(body ? { "Content-Type": "application/json" } : {}) },
        body: body ? JSON.stringify(body) : undefined,
      });
      return response.status === 204 ? null : response.json();
    },

    async upload(courseId, file, type) {
      const form = new FormData();
      form.append("file", file);
      form.append("type", type);
      // No Content-Type here: the browser adds it with the form's boundary.
      const response = await send(`/v1/courses/${courseId}/materials`, { method: "POST", headers: headers(), body: form });
      return response.json();
    },

    // Server-Sent Events over fetch. EventSource can't POST or send a login header.
    async stream(path, body, onText) {
      const response = await send(path, {
        method: "POST",
        headers: { ...headers(), "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "";
      try {
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += value;
          let end;
          while ((end = buffer.indexOf("\n\n")) >= 0) {
            const block = buffer.slice(0, end);
            buffer = buffer.slice(end + 2);
            const name = block.match(/^event: (.*)$/m)?.[1];
            const data = block.match(/^data: (.*)$/m)?.[1];
            if (!name || !data) continue; // a keep-alive comment
            const payload = JSON.parse(data);
            if (name === "delta") onText(payload.text);
            if (name === "done") return payload;
            if (name === "error") throw new ApiError(200, payload.error);
          }
        }
      } catch (e) {
        if (e instanceof ApiError) throw e;
      }
      throw new ApiError(0, { message: "The connection dropped. Try again: you won't be charged twice." });
    },
  };
}
