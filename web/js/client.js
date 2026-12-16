const PREFIX = "/user-profiles";

export class ApiError extends Error {
    constructor(message, code, status = 0) {
        super(message);
        this.code = code;
        this.status = status;
    }
}

/** @param {(path: string, options?: RequestInit) => Promise<Response>} fetcher */
export function createClient(fetcher, getClientId = () => undefined) {
    async function request(path, body) {
        const options = { cache: "no-store" };
        if (body !== undefined) {
            options.method = "POST";
            options.headers = { "Content-Type": "application/json", "X-User-Profiles": "1" };
            options.body = JSON.stringify({ client_id: getClientId(), ...body });
        }
        let response;
        try {
            response = await fetcher(PREFIX + path, options);
        } catch {
            throw new ApiError("ComfyUI is not responding", "offline");
        }
        if (!response.ok) {
            const error = await response.json().catch(() => ({}));
            throw new ApiError(
                error.message ?? `Request failed (${response.status})`,
                error.code,
                response.status,
            );
        }
        return response;
    }

    async function json(path, body) {
        return (await request(path, body)).json();
    }

    async function stream(path, body, onProgress = () => {}) {
        const response = await request(path, body);
        const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
        let buffer = "";
        while (true) {
            const { done, value } = await reader.read();
            buffer += value ?? "";
            const lines = buffer.split("\n");
            buffer = done ? "" : lines.pop();
            for (const line of lines.filter(Boolean)) {
                const event = JSON.parse(line);
                if (event.type === "error") throw new ApiError(event.message, event.code);
                if (event.type === "done") return event;
                onProgress(event);
            }
            if (done) throw new ApiError("The connection was lost", "offline");
        }
    }

    const profilePath = (id) => `/profiles/${encodeURIComponent(id)}`;

    return {
        state: () => json("/state"),
        folders: (path) => json(`/folders?path=${encodeURIComponent(path)}`),
        skip: () => json("/skip", {}),
        activity: () => json("/activity", {}),
        create: (data) => json("/profiles", data),
        update: (id, data) => json(profilePath(id), data),
        unlock: (data, onProgress) => stream("/unlock", data, onProgress),
        lock: (data, onProgress) => stream("/lock", data, onProgress),
        rescue: (data, onProgress) => stream("/rescue", data, onProgress),
        remove: (id, data, onProgress) => stream(`${profilePath(id)}/delete`, data, onProgress),
    };
}
