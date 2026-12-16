let nextId = 0;

/** Create an element. Children are always inserted as text or nodes, never as HTML. */
export function h(tag, props = {}, ...children) {
    const element = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
        if (value === undefined || value === null || value === false) continue;
        if (key.startsWith("on")) element.addEventListener(key.slice(2), value);
        else if (key === "className" || typeof value !== "string") element[key] = value;
        else element.setAttribute(key, value);
    }
    element.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
    return element;
}

export function button(label, onclick, variant = "secondary") {
    return h("button", { type: "button", className: `cup-button cup-${variant}`, onclick }, label);
}

export function field(label, input, hint, content = input) {
    input.id ||= `cup-field-${nextId++}`;
    const hintId = `${input.id}-hint`;
    if (hint) input.setAttribute("aria-describedby", hintId);
    return h(
        "div",
        { className: "cup-field" },
        h("label", { for: input.id }, label),
        content,
        hint && h("small", { id: hintId }, hint),
    );
}

export function checkbox(label, checked, hint) {
    const input = h("input", { type: "checkbox", checked });
    const row = h(
        "div",
        { className: "cup-checkbox" },
        h("label", {}, input, h("span", {}, label)),
        hint && h("small", {}, hint),
    );
    return { input, row };
}

export function passwordInput(autocomplete = "current-password") {
    return h("input", { type: "password", className: "cup-input", autocomplete, maxlength: "1024" });
}

export function badge(profile) {
    if (profile.encrypt) return h("span", { className: "cup-badge" }, "Encrypted");
    if (profile.protected) return h("span", { className: "cup-badge" }, "Password");
    return null;
}

export function errorBox() {
    const element = h("div", { className: "cup-error", role: "alert", hidden: true });
    return {
        element,
        show(message, ...actions) {
            element.replaceChildren(h("span", {}, message), ...actions);
            element.hidden = false;
        },
        clear() {
            element.hidden = true;
        },
    };
}

const STAGES = { encrypt: "Encrypting files", decrypt: "Decrypting files" };

export function progressView(title) {
    const heading = h("h2", {}, title);
    const bar = h("progress", { className: "cup-progress", "aria-label": title });
    const detail = h("p", { className: "cup-progress-detail" });
    return {
        element: h("div", { className: "cup-screen", "aria-busy": "true" }, heading, bar, detail),
        update({ stage, current, total, file }) {
            heading.textContent = STAGES[stage] ?? title;
            bar.max = total;
            bar.value = current;
            detail.textContent = `${current} of ${total} · ${file}`;
        },
    };
}

export function failuresView(failures, message, ...actions) {
    const shown = failures.slice(0, 20);
    return h(
        "div",
        { className: "cup-screen" },
        h("h2", {}, failures.length === 1 ? "1 file needs attention" : `${failures.length} files need attention`),
        h("p", {}, message),
        h(
            "ul",
            { className: "cup-failures" },
            shown.map(({ file, error }) => h("li", {}, h("strong", {}, file), h("span", {}, error))),
            failures.length > shown.length && h("li", {}, `and ${failures.length - shown.length} more`),
        ),
        h("div", { className: "cup-actions" }, actions),
    );
}

/**
 * Confirmation form, with a password field when the profile is protected.
 * `submit({ password, force })` must reject with an ApiError when it fails.
 */
export function unlockForm(profile, label, submit, onCancel) {
    const error = errorBox();
    const password = profile.protected ? passwordInput() : null;
    const confirm = h("button", { type: "submit", className: "cup-button cup-primary" }, label);
    let pending = false;

    function fail(failure) {
        if (failure.code === "queue_busy") {
            error.show(failure.message, button("Stop and continue", () => run(true), "danger"));
            return;
        }
        error.show(failure.message);
        if (failure.code === "wrong_password") password?.select();
    }

    async function run(force = false) {
        if (pending) return;
        if (password && !password.value) {
            password.focus();
            return;
        }
        pending = true;
        confirm.disabled = true;
        error.clear();
        try {
            await submit({ password: password?.value ?? "", force });
        } catch (failure) {
            fail(failure);
        } finally {
            pending = false;
            confirm.disabled = false;
        }
    }

    const form = h(
        "form",
        {
            className: "cup-unlock",
            onsubmit: (event) => {
                event.preventDefault();
                run();
            },
        },
        // Lets password managers tell the profiles apart.
        password && h("input", { type: "text", name: "username", autocomplete: "username", value: profile.name, hidden: true, readOnly: true }),
        password && field("Password", password),
        error.element,
        h("div", { className: "cup-actions" }, onCancel && button("Cancel", onCancel), confirm),
    );
    return { form, fail, focus: () => (password ?? confirm).focus() };
}
