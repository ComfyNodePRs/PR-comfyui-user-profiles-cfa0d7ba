import { app } from "../../../scripts/app.js";
import { api } from "../../../scripts/api.js";
import { createClient } from "./client.js";
import { ProfilesDialog } from "./dialog.js";

const ACTIVITY_INTERVAL = 30_000;
const RECHECK_INTERVAL = 2_000;
const COMMAND = "UserProfiles.Open";
const TOOLTIP = "Switch, lock or edit profiles";

const client = createClient((path, options) => api.fetchApi(path, options), () => api.clientId);
let state = { active: null, in_use: false, profiles: [] };
let leaving = false;
let lastActivity = 0;
let recheck;
let hadProfile = false;

const style = document.createElement("link");
style.rel = "stylesheet";
style.href = new URL("../css/profiles.css", import.meta.url).href;
document.head.append(style);

function activeName() {
    return state.profiles.find(({ id }) => id === state.active)?.name ?? "Profiles";
}

async function refreshState() {
    const previous = activeName();
    try {
        state = await client.state();
    } catch {
        return false;
    }
    // ComfyUI reads the button label only once, so later changes go through the DOM.
    const target = document.querySelector(`button[aria-label="${TOOLTIP}"]`);
    const label = [...(target?.querySelectorAll("*") ?? [])].find(
        (element) => !element.children.length && element.textContent.trim() === previous,
    );
    if (label) label.textContent = activeName();
    return true;
}

/** Go to the lock screen without leaving private images on display. */
function leave() {
    if (leaving) return;
    leaving = true;
    const cover = document.createElement("div");
    cover.className = "cup-cover";
    document.body.append(cover);
    // ComfyUI keeps unsaved workflows as drafts, so its confirmation would only block the lock.
    window.addEventListener("beforeunload", (event) => event.stopImmediatePropagation(), { capture: true });
    location.reload();
}

/** Keeps checking while ComfyUI restarts or another operation runs. */
async function leaveIfLockedOut() {
    clearTimeout(recheck);
    hadProfile ||= state.active !== null;
    const reachable = await refreshState();
    if (!reachable || state.busy) {
        recheck = setTimeout(leaveIfLockedOut, RECHECK_INTERVAL);
        return;
    }
    if (state.active === null && (state.in_use || hadProfile)) leave();
    hadProfile = false;
}

function reportActivity() {
    const now = Date.now();
    if (!state.active || now - lastActivity < ACTIVITY_INTERVAL) return;
    lastActivity = now;
    client.activity().catch(() => {});
}

const dialog = new ProfilesDialog(client, {
    async onUnlocked(profile) {
        await refreshState();
        // Reloads the file lists in nodes such as Load Image.
        await app.refreshComboInNodes();
        app.extensionManager?.toast?.add({ severity: "success", summary: `Profile: ${profile.name}`, life: 3000 });
    },
    onLocked: leave,
    onChanged: refreshState,
});

await refreshState();

app.registerExtension({
    name: "femanzo.UserProfiles",
    commands: [{ id: COMMAND, label: "Open profiles", icon: "pi pi-user", function: () => dialog.open() }],
    menuCommands: [{ path: ["Extensions"], commands: [COMMAND] }],
    actionBarButtons: [{ icon: "pi pi-user", label: activeName(), tooltip: TOOLTIP, onClick: () => dialog.open() }],
    setup() {
        api.addEventListener("user_profiles.changed", ({ detail }) => {
            if (detail.client_id && detail.client_id === api.clientId) return;
            if (detail.action === "locked") leave();
            else leaveIfLockedOut();
        });
        api.addEventListener("reconnecting", leaveIfLockedOut);
        for (const type of ["pointerdown", "keydown", "wheel"]) {
            window.addEventListener(type, reportActivity, { capture: true, passive: true });
        }
    },
});
