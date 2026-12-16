import { createClient } from "./client.js";
import { badge, button, failuresView, h, progressView, unlockForm } from "./ui.js";

const BUSY_POLL = 1000;

const root = document.getElementById("app");
const client = createClient((path, options) => fetch(path.slice(1), options));

const enter = () => location.reload();

function show(...content) {
    root.replaceChildren(...content.filter(Boolean));
}

function showRetry(message) {
    show(
        h("h1", {}, "Profiles"),
        h("p", {}, message),
        h("div", { className: "cup-actions" }, button("Try again", load, "primary")),
    );
}

async function load() {
    let state;
    try {
        state = await client.state();
    } catch (error) {
        showRetry(error.message);
        return;
    }
    if (state.busy) {
        show(progressView("Finishing the previous profile").element);
        setTimeout(load, BUSY_POLL);
    } else if (!state.profiles.length) {
        enter();
    } else {
        choose(state, state.profiles.length === 1 ? state.profiles[0] : null);
    }
}

function choose(state, selected) {
    const options = state.profiles.map((profile) =>
        h(
            "button",
            {
                type: "button",
                className: "cup-choice",
                "aria-pressed": String(profile === selected),
                onclick: () => choose(state, profile),
            },
            h("strong", {}, profile.name),
            badge(profile),
        ));
    const view = selected
        && unlockForm(selected, selected.protected ? "Unlock" : "Open", (values) => open(selected, values));
    show(
        h("h1", {}, "Choose a profile"),
        h("div", { className: "cup-choices" }, options),
        view?.form,
        !state.in_use && h("button", { type: "button", className: "cup-link", onclick: skip }, "Continue without a profile"),
    );
    if (view) view.focus();
    else options[0].focus();
}

async function open(profile, values) {
    const previous = [...root.childNodes];
    const progress = progressView("Opening profile");
    show(progress.element);
    let failures;
    try {
        ({ failures } = await client.unlock({ id: profile.id, ...values }, progress.update));
    } catch (error) {
        show(...previous);
        throw error;
    }
    if (!failures.length) {
        enter();
        return;
    }
    show(
        failuresView(
            failures,
            "The profile is open, but these files could not be converted. They were not changed.",
            button("Continue", enter, "primary"),
        ),
    );
}

async function skip() {
    try {
        await client.skip();
        enter();
    } catch (error) {
        showRetry(error.message);
    }
}

load();
