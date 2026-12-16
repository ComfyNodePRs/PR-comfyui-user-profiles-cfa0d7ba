import {
    badge, button, checkbox, errorBox, failuresView, field, h, passwordInput, progressView, unlockForm,
} from "./ui.js";

const NOT_CONVERTED = "The profile is open, but these files could not be converted. They were not changed.";

/**
 * The profiles window inside ComfyUI.
 * Hooks: `onUnlocked(profile)` after a switch, `onLocked()` after locking, `onChanged()` after edits.
 */
export class ProfilesDialog {
    constructor(client, hooks) {
        this.client = client;
        this.hooks = hooks;
        this.working = false;
        this.body = h("div", { className: "cup-body" });
        this.element = h(
            "dialog",
            {
                className: "cup-dialog cup",
                "aria-label": "Profiles",
                // Keep ComfyUI shortcuts from firing while typing here.
                onkeydown: (event) => event.stopPropagation(),
                oncancel: (event) => {
                    if (this.working) event.preventDefault();
                },
                onclick: (event) => {
                    if (event.target === this.element && !this.working) this.close();
                },
            },
            this.body,
        );
    }

    async open() {
        if (!this.element.isConnected) document.body.append(this.element);
        if (!this.element.open) this.element.showModal();
        if (!this.working) await this.showList();
    }

    close() {
        this.element.close();
    }

    show(...content) {
        this.body.replaceChildren(...content.filter(Boolean));
    }

    /** Run a streamed operation behind a progress screen and restore the old screen on failure. */
    async work(title, operation) {
        const previous = [...this.body.childNodes];
        const progress = progressView(title);
        this.working = true;
        this.show(progress.element);
        try {
            return await operation(progress.update);
        } catch (error) {
            this.show(...previous);
            throw error;
        } finally {
            this.working = false;
        }
    }

    async showList() {
        try {
            this.state = await this.client.state();
        } catch (error) {
            this.show(
                h("p", {}, error.message),
                h("div", { className: "cup-actions" }, button("Close", () => this.close())),
            );
            return;
        }
        const { profiles, can_manage: canManage } = this.state;
        this.show(
            h("h2", {}, "Profiles"),
            profiles.length
                ? h("ul", { className: "cup-list" }, profiles.map((profile) => this.profileRow(profile)))
                : h("p", {}, "A profile has its own input and output folders. Add a password to encrypt them whenever the profile is locked."),
            !canManage && h("p", { className: "cup-note" }, "Profiles can only be created or edited on the computer that runs ComfyUI."),
            h(
                "div",
                { className: "cup-actions" },
                button("Close", () => this.close()),
                canManage && button("New profile", () => this.showEditor(), profiles.length ? "secondary" : "primary"),
            ),
        );
    }

    profileRow(profile) {
        const isActive = profile.id === this.state.active;
        const canEdit = this.state.can_manage && profile.input_folder !== undefined;
        const slot = h("div");
        const actions = h("div", { className: "cup-row-actions" });

        const confirm = (target, label, submit) => {
            const view = unlockForm(target, label, submit, () => {
                slot.replaceChildren();
                actions.hidden = false;
            });
            slot.replaceChildren(view.form);
            actions.hidden = true;
            view.focus();
            return view;
        };
        // Runs at once, and only shows a form when the operation needs an answer.
        const attempt = async (label, submit) => {
            try {
                await submit({ password: "", force: false });
            } catch (error) {
                confirm({ protected: false }, label, submit).fail(error);
            }
        };

        if (isActive) {
            actions.append(button(profile.protected ? "Lock" : "Leave", () => attempt("Try again", (values) => this.lock(values))));
        } else {
            const open = (values) => this.unlock(profile, values);
            actions.append(
                button("Open", () => (profile.protected ? confirm(profile, "Unlock", open) : attempt("Try again", open)), "primary"),
            );
        }
        if (canEdit) {
            actions.append(button("Edit", () => this.showEditor(profile)));
            if (!isActive) actions.append(button("Delete", () => this.showDelete(profile)));
        }

        return h(
            "li",
            { className: "cup-row", "aria-current": isActive ? "true" : undefined },
            h(
                "div",
                { className: "cup-row-main" },
                h(
                    "div",
                    { className: "cup-row-name" },
                    h("strong", {}, profile.name),
                    isActive && h("span", { className: "cup-badge cup-active" }, "In use"),
                    badge(profile),
                ),
                actions,
            ),
            slot,
        );
    }

    async unlock(profile, { password, force }) {
        const { failures } = await this.work("Opening profile", (onProgress) =>
            this.client.unlock({ id: profile.id, password, force }, onProgress));
        await this.hooks.onUnlocked(profile);
        if (failures.length) await this.showOpenFailures(failures);
        else this.close();
    }

    async showOpenFailures(failures) {
        const state = await this.client.state();
        const active = state.profiles.find(({ id }) => id === state.active);
        this.show(
            failuresView(
                failures,
                NOT_CONVERTED,
                active?.has_old_files && button("Try an older password", () => this.showRescue()),
                button("Close", () => this.close(), "primary"),
            ),
        );
    }

    showRescue() {
        const view = unlockForm(
            { name: "", protected: true },
            "Recover files",
            async ({ password }) => {
                const { failures } = await this.work("Recovering files", (onProgress) =>
                    this.client.rescue({ old_password: password }, onProgress));
                if (failures.length) await this.showOpenFailures(failures);
                else await this.showList();
            },
            () => this.showList(),
        );
        this.show(
            h("h2", {}, "Recover old files"),
            h("p", {}, "Version 1 did not re-encrypt files when the password changed. Enter the password that was in use when these files were encrypted."),
            view.form,
        );
        view.focus();
    }

    async lock({ force }) {
        const { failures } = await this.work("Locking profile", (onProgress) =>
            this.client.lock({ force }, onProgress));
        if (!failures.length) {
            this.hooks.onLocked();
            return;
        }
        this.working = true;
        this.show(
            failuresView(
                failures,
                "The profile is locked, but these files are still readable, usually because another program has them open. ComfyUI keeps trying to encrypt them.",
                button("Continue", () => this.hooks.onLocked(), "primary"),
            ),
        );
    }

    showDelete(profile) {
        const remove = async ({ password }, force = false) => {
            await this.work("Deleting profile", (onProgress) =>
                this.client.remove(profile.id, { password, force }, onProgress));
            await this.hooks.onChanged();
            await this.showList();
        };
        const confirmLoss = (message, password) => {
            const error = errorBox();
            this.show(
                h("h2", {}, `Delete ${profile.name}?`),
                h("p", {}, `${message}. If you delete it anyway, those files can never be opened again.`),
                error.element,
                h(
                    "div",
                    { className: "cup-actions" },
                    button("Keep profile", () => this.showList()),
                    button("Delete anyway", () => remove({ password }, true).catch((failure) => error.show(failure.message)), "danger"),
                ),
            );
        };
        const view = unlockForm(
            profile,
            "Delete",
            async (values) => {
                try {
                    await remove(values);
                } catch (error) {
                    if (error.code !== "decrypt_failed") throw error;
                    confirmLoss(error.message, values.password);
                }
            },
            () => this.showList(),
        );
        this.show(
            h("h2", {}, `Delete ${profile.name}?`),
            h("p", {}, profile.encrypt
                ? "Your files are decrypted and stay in their folders. Only the profile is removed."
                : "Your files stay in their folders. Only the profile is removed."),
            view.form,
        );
        view.focus();
    }

    showEditor(profile) {
        const error = errorBox();
        const name = h("input", { className: "cup-input", value: profile?.name ?? "", maxlength: "64", required: true, autocomplete: "off" });
        const current = profile?.protected ? passwordInput() : null;
        const password = passwordInput("new-password");
        const repeat = passwordInput("new-password");
        const remove = checkbox("Remove the password", false);
        const encrypt = checkbox(
            "Encrypt files when locked",
            profile?.encrypt ?? true,
            "Encrypts everything inside the two folders below. Without the password, the files cannot be recovered.",
        );
        const input = this.folderInput(profile?.input_folder);
        const output = this.folderInput(profile?.output_folder);
        const minutes = h("input", { type: "number", className: "cup-input", min: "0", max: "1440", step: "1", value: String(profile?.auto_lock_minutes ?? 15) });
        const lockOnExit = checkbox(
            "Encrypt when ComfyUI closes",
            profile?.lock_on_exit ?? true,
            "Also after a crash or when its window is closed.",
        );
        const save = h("button", { type: "submit", className: "cup-button cup-primary" }, profile ? "Save" : "Create profile");

        const sync = () => {
            const removing = remove.input.checked;
            password.disabled = removing;
            repeat.disabled = removing;
            encrypt.input.disabled = removing || !(profile?.protected || password.value);
        };
        remove.input.addEventListener("change", sync);
        password.addEventListener("input", sync);
        sync();

        const submit = async () => {
            const data = {
                name: name.value,
                encrypt: encrypt.input.checked && !encrypt.input.disabled,
                input_folder: input.text.value.trim(),
                output_folder: output.text.value.trim(),
                auto_lock_minutes: Number(minutes.value),
                lock_on_exit: lockOnExit.input.checked,
            };
            if (!profile) {
                await this.client.create({ ...data, password: password.value });
                return;
            }
            if (remove.input.checked) data.new_password = "";
            else if (password.value) data.new_password = password.value;
            await this.client.update(profile.id, { ...data, password: current?.value ?? "" });
        };

        const form = h(
            "form",
            {
                className: "cup-form",
                onsubmit: async (event) => {
                    event.preventDefault();
                    error.clear();
                    if (!password.disabled && password.value !== repeat.value) {
                        error.show("The passwords do not match");
                        repeat.select();
                        return;
                    }
                    save.disabled = true;
                    try {
                        await submit();
                        await this.hooks.onChanged();
                        await this.showList();
                    } catch (failure) {
                        error.show(failure.message);
                        if (failure.code === "wrong_password") current?.select();
                    } finally {
                        save.disabled = false;
                    }
                },
            },
            field("Name", name),
            current && field("Current password", current),
            field(
                profile?.protected ? "New password" : "Password",
                password,
                profile?.protected ? "Leave empty to keep the current one." : "At least 8 characters. Leave empty for a profile without protection.",
            ),
            field("Repeat password", repeat),
            profile?.protected && remove.row,
            encrypt.row,
            field("Input folder", input.text, "Leave empty for a private folder, or for the default one without a password.", input.element),
            field("Output folder", output.text, undefined, output.element),
            field("Lock after inactivity (minutes)", minutes, "Use 0 to never lock automatically."),
            lockOnExit.row,
            error.element,
            h("div", { className: "cup-actions" }, button("Cancel", () => this.showList()), save),
        );
        this.show(h("h2", {}, profile ? `Edit ${profile.name}` : "New profile"), form);
        name.focus();
    }

    folderInput(value = "") {
        const text = h("input", { className: "cup-input", value, spellcheck: false, autocomplete: "off" });
        const browser = h("div", { className: "cup-folders", hidden: true });
        const list = async (path) => {
            browser.hidden = false;
            let listing;
            try {
                listing = await this.client.folders(path);
            } catch (error) {
                if (path) await list("");
                else browser.replaceChildren(h("p", {}, error.message));
                return;
            }
            const choose = () => {
                text.value = listing.path;
                browser.hidden = true;
            };
            browser.replaceChildren(
                h(
                    "div",
                    { className: "cup-folders-head" },
                    h("span", {}, listing.path || "Allowed folders"),
                    listing.path && button("Use this folder", choose, "primary"),
                ),
                h(
                    "ul",
                    {},
                    listing.parent !== null && h("li", {}, button("Up", () => list(listing.parent), "entry")),
                    listing.folders.map((folder) => h("li", {}, button(folder.name, () => list(folder.path), "entry"))),
                ),
            );
        };
        const browse = button("Browse", () => {
            if (browser.hidden) list(text.value.trim());
            else browser.hidden = true;
        });
        const element = h("div", {}, h("div", { className: "cup-folder-row" }, text, browse), browser);
        return { element, text };
    }
}
