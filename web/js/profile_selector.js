import { app } from "/scripts/app.js";
import { $el } from "/scripts/ui.js";

console.log("[User Profiles] JavaScript module loaded");

class UserProfilesManager {
    constructor() {
        this.modal = null;
        this.overlay = null;
        this.profiles = [];
        this.currentProfile = null;
        this.isAuthenticated = false;
        this.mode = 'login'; // 'login', 'create', 'manage'
    }

    async init() {
        // Load CSS
        this.loadStyles();

        // Check current status
        await this.checkStatus();

        // Always fetch profiles (needed for UI to check encryption status)
        await this.fetchProfiles();

        // Show login modal if not authenticated
        if (!this.isAuthenticated) {
            this.showModal();
        }

        // Add menu button to toolbar
        await this.addMenuButton();
    }

    loadStyles() {
        const link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = 'extensions/comfyui-user-profiles/css/profile_selector.css';
        document.head.appendChild(link);
    }

    async checkStatus() {
        try {
            const response = await fetch('/user-profiles/status');
            const data = await response.json();
            this.isAuthenticated = data.authenticated;
            this.currentProfile = data.current_profile;
        } catch (error) {
            console.error('[User Profiles] Error checking status:', error);
        }
    }

    async fetchProfiles() {
        try {
            const response = await fetch('/user-profiles/list');
            const data = await response.json();
            this.profiles = data.profiles || [];
            this.currentProfile = data.current_profile;
        } catch (error) {
            console.error('[User Profiles] Error fetching profiles:', error);
            this.profiles = [];
        }
    }

    async addMenuButton() {
        // Try to add to ComfyUI native toolbar
        try {
            if (app.menu?.settingsGroup) {
                // Import ComfyButton dynamically
                const { ComfyButton } = await import('/scripts/ui/components/button.js');

                // Create the profile button for the toolbar
                const profileButton = new ComfyButton({
                    icon: "person",
                    tooltip: `Profile: ${this.currentProfile || 'None'}`,
                    action: () => this.showModal('manage'),
                    classList: "comfyui-button comfyui-menu-mobile-collapse",
                });

                // Add icon and profile name as text content
                const iconSpan = $el('span', {
                    className: 'user-profiles-toolbar-icon',
                    textContent: '👤'
                });
                const textSpan = $el('span', {
                    className: 'user-profiles-toolbar-text',
                    textContent: this.currentProfile || 'Profile'
                });
                profileButton.element.appendChild(iconSpan);
                profileButton.element.appendChild(textSpan);
                profileButton.element.classList.add('user-profiles-toolbar-btn');

                // Insert before settings group
                app.menu.settingsGroup.element.before(profileButton.element);

                // Store reference for updates
                this.toolbarButton = profileButton;
                this.toolbarTextSpan = textSpan;

                console.log("[User Profiles] Added button to native toolbar");
            } else {
                // Fallback: create floating button if toolbar not available
                this.createFloatingButton();
            }
        } catch (error) {
            console.warn("[User Profiles] Could not add to toolbar, using floating button:", error);
            this.createFloatingButton();
        }
    }

    createFloatingButton() {
        const floatingBtn = document.createElement('div');
        floatingBtn.className = 'user-profiles-floating-btn';
        floatingBtn.innerHTML = `
            <span class="user-profiles-floating-icon">👤</span>
            <span class="user-profiles-floating-text">${this.currentProfile || 'No Profile'}</span>
        `;
        floatingBtn.onclick = () => this.showModal('manage');
        floatingBtn.title = 'Click to manage profiles';
        document.body.appendChild(floatingBtn);
        this.floatingBtn = floatingBtn;
    }

    updateProfileButton() {
        // Update toolbar button if exists
        if (this.toolbarTextSpan) {
            this.toolbarTextSpan.textContent = this.currentProfile || 'Profile';
        }
        if (this.toolbarButton) {
            this.toolbarButton.tooltip = `Profile: ${this.currentProfile || 'None'}`;
        }
        // Update floating button if exists
        if (this.floatingBtn) {
            const textSpan = this.floatingBtn.querySelector('.user-profiles-floating-text');
            if (textSpan) {
                textSpan.textContent = this.currentProfile || 'No Profile';
            }
        }
    }

    showModal(mode = 'login') {
        this.mode = mode;
        this.createModal();
        this.overlay.style.display = 'flex';
        this.fetchProfiles().then(() => this.renderModalContent());
    }

    hideModal() {
        if (this.overlay) {
            this.overlay.style.display = 'none';
        }
    }

    createModal() {
        // Remove existing modal
        if (this.overlay) {
            this.overlay.remove();
        }

        // Create overlay
        this.overlay = document.createElement('div');
        this.overlay.className = 'user-profiles-overlay';

        // Create modal
        this.modal = document.createElement('div');
        this.modal.className = 'user-profiles-modal';

        this.overlay.appendChild(this.modal);
        document.body.appendChild(this.overlay);

        // Prevent closing by clicking overlay when not authenticated
        this.overlay.onclick = (e) => {
            if (e.target === this.overlay && this.isAuthenticated) {
                this.hideModal();
            }
        };
    }

    renderModalContent() {
        if (this.mode === 'create') {
            this.renderCreateProfile();
        } else if (this.mode === 'manage' && this.isAuthenticated) {
            this.renderManageProfiles();
        } else {
            this.renderLogin();
        }
    }

    renderLogin() {
        const hasProfiles = this.profiles.length > 0;

        this.modal.innerHTML = `
            <div class="user-profiles-header">
                <h2>🔐 ComfyUI User Profiles</h2>
                <p>Select your profile to continue</p>
            </div>
            <div class="user-profiles-content">
                ${hasProfiles ? `
                    <div class="user-profiles-form">
                        <label for="profile-select">Profile</label>
                        <select id="profile-select" class="user-profiles-select">
                            ${this.profiles.map(p => `
                                <option value="${this.escapeHtml(p.name)}"
                                        data-has-password="${p.has_password}">
                                    ${this.escapeHtml(p.name)} ${p.has_password ? '🔒' : ''}
                                </option>
                            `).join('')}
                        </select>

                        <div id="password-container" style="display: none;">
                            <label for="profile-password">Password</label>
                            <input type="password" id="profile-password"
                                   class="user-profiles-input"
                                   placeholder="Enter password">
                        </div>

                        <div id="login-error" class="user-profiles-error" style="display: none;"></div>

                        <button id="login-btn" class="user-profiles-btn user-profiles-btn-primary">
                            Login
                        </button>
                    </div>
                    <div class="user-profiles-divider">or</div>
                ` : `
                    <div class="user-profiles-empty">
                        <p>No profiles found. Create your first profile to get started.</p>
                    </div>
                `}
                <button id="create-profile-btn" class="user-profiles-btn user-profiles-btn-secondary">
                    + Create New Profile
                </button>
            </div>
        `;

        // Bind events
        const profileSelect = this.modal.querySelector('#profile-select');
        const passwordContainer = this.modal.querySelector('#password-container');
        const loginBtn = this.modal.querySelector('#login-btn');
        const createBtn = this.modal.querySelector('#create-profile-btn');
        const passwordInput = this.modal.querySelector('#profile-password');

        if (profileSelect) {
            // Show/hide password based on selection
            const updatePasswordVisibility = () => {
                const selected = profileSelect.selectedOptions[0];
                const hasPassword = selected?.dataset.hasPassword === 'true';
                passwordContainer.style.display = hasPassword ? 'block' : 'none';
                if (!hasPassword && passwordInput) {
                    passwordInput.value = '';
                }
            };

            profileSelect.onchange = updatePasswordVisibility;
            updatePasswordVisibility();

            loginBtn.onclick = () => this.handleLogin();

            // Allow Enter key to submit
            passwordInput?.addEventListener('keypress', (e) => {
                if (e.key === 'Enter') this.handleLogin();
            });
        }

        createBtn.onclick = () => {
            this.mode = 'create';
            this.renderModalContent();
        };
    }

    renderCreateProfile() {
        this.modal.innerHTML = `
            <div class="user-profiles-header">
                <h2>✨ Create New Profile</h2>
                <p>Set up a new profile with custom folders</p>
            </div>
            <div class="user-profiles-content">
                <div class="user-profiles-form">
                    <label for="new-profile-name">Profile Name *</label>
                    <input type="text" id="new-profile-name"
                           class="user-profiles-input"
                           placeholder="e.g., Work, Personal, Client">

                    <label for="new-profile-password">Password (optional)</label>
                    <input type="password" id="new-profile-password"
                           class="user-profiles-input"
                           placeholder="Leave empty for no password">

                    <label for="new-profile-password-confirm">Confirm Password</label>
                    <input type="password" id="new-profile-password-confirm"
                           class="user-profiles-input"
                           placeholder="Confirm password">

                    <label for="new-input-folder">Input Folder</label>
                    <div class="user-profiles-folder-input-group">
                        <input type="text" id="new-input-folder"
                               class="user-profiles-input"
                               placeholder="e.g., C:/ComfyUI/input/work">
                        <button type="button" class="user-profiles-btn-browse" id="browse-input-btn">Browse</button>
                    </div>
                    <small class="user-profiles-hint">Custom folder for input images. Leave empty for default.</small>

                    <label for="new-output-folder">Output Folder</label>
                    <div class="user-profiles-folder-input-group">
                        <input type="text" id="new-output-folder"
                               class="user-profiles-input"
                               placeholder="e.g., C:/ComfyUI/output/work">
                        <button type="button" class="user-profiles-btn-browse" id="browse-output-btn">Browse</button>
                    </div>
                    <small class="user-profiles-hint">Custom folder for generated images. Leave empty for default.</small>

                    <div class="user-profiles-checkbox-group">
                        <label class="user-profiles-checkbox-label">
                            <input type="checkbox" id="new-encrypt-folders">
                            <span>🔐 Encrypt folders when logged out</span>
                        </label>
                        <small class="user-profiles-hint">Files will be encrypted when you logout and decrypted when you login. Requires password.</small>
                    </div>

                    <div id="create-error" class="user-profiles-error" style="display: none;"></div>

                    <div class="user-profiles-btn-group">
                        <button id="back-btn" class="user-profiles-btn user-profiles-btn-secondary">
                            ← Back
                        </button>
                        <button id="create-btn" class="user-profiles-btn user-profiles-btn-primary">
                            Create Profile
                        </button>
                    </div>
                </div>
            </div>
        `;

        // Bind events
        const backBtn = this.modal.querySelector('#back-btn');
        const createBtn = this.modal.querySelector('#create-btn');

        backBtn.onclick = () => {
            this.mode = 'login';
            this.renderModalContent();
        };

        createBtn.onclick = () => this.handleCreateProfile();

        // Browse buttons for folder selection
        const inputFolderInput = this.modal.querySelector('#new-input-folder');
        const outputFolderInput = this.modal.querySelector('#new-output-folder');

        this.modal.querySelector('#browse-input-btn').onclick = () => {
            this.showFolderBrowser(inputFolderInput, 'Select Input Folder');
        };

        this.modal.querySelector('#browse-output-btn').onclick = () => {
            this.showFolderBrowser(outputFolderInput, 'Select Output Folder');
        };

        // Allow Enter key in last field to submit
        outputFolderInput?.addEventListener('keypress', (e) => {
            if (e.key === 'Enter') this.handleCreateProfile();
        });
    }

    truncatePath(path, maxLength = 40) {
        if (!path || path === 'default') return 'default';
        if (path.length <= maxLength) return path;

        // Try to show the last meaningful part of the path
        const parts = path.replace(/\\/g, '/').split('/');
        const lastParts = parts.slice(-2).join('/');

        if (lastParts.length <= maxLength - 3) {
            return '...' + lastParts;
        }

        return '...' + path.slice(-(maxLength - 3));
    }

    renderManageProfiles() {
        this.modal.innerHTML = `
            <div class="user-profiles-header">
                <h2>⚙️ Manage Profiles</h2>
                <p>Current profile: <strong>${this.escapeHtml(this.currentProfile || 'None')}</strong></p>
            </div>
            <div class="user-profiles-content">
                <div class="user-profiles-list">
                    ${this.profiles.map(p => `
                        <div class="user-profiles-item ${p.name === this.currentProfile ? 'active' : ''}">
                            <div class="user-profiles-item-info">
                                <span class="user-profiles-item-name">
                                    ${this.escapeHtml(p.name)}
                                    ${p.has_password ? '🔒' : ''}
                                    ${p.encrypt_folders ? '<span class="user-profiles-encryption-badge">🔐 Encrypted</span>' : ''}
                                    ${p.name === this.currentProfile ? '✓' : ''}
                                </span>
                                <small class="user-profiles-item-folders" title="In: ${this.escapeHtml(p.input_folder || 'default')}&#10;Out: ${this.escapeHtml(p.output_folder || 'default')}">
                                    📁 In: ${this.escapeHtml(this.truncatePath(p.input_folder))}<br>
                                    📂 Out: ${this.escapeHtml(this.truncatePath(p.output_folder))}
                                </small>
                            </div>
                            <div class="user-profiles-item-actions">
                                ${p.name !== this.currentProfile ? `
                                    <button class="user-profiles-btn-small switch-btn"
                                            data-profile="${this.escapeHtml(p.name)}"
                                            data-has-password="${p.has_password}">
                                        Switch
                                    </button>
                                ` : ''}
                                <button class="user-profiles-btn-small edit-btn"
                                        data-profile="${this.escapeHtml(p.name)}">
                                    Edit
                                </button>
                                <button class="user-profiles-btn-small delete-btn"
                                        data-profile="${this.escapeHtml(p.name)}">
                                    Delete
                                </button>
                            </div>
                        </div>
                    `).join('')}
                </div>

                <div class="user-profiles-btn-group">
                    <button id="create-new-btn" class="user-profiles-btn user-profiles-btn-secondary">
                        + Create New Profile
                    </button>
                    <button id="logout-btn" class="user-profiles-btn user-profiles-btn-danger">
                        Logout
                    </button>
                    <button id="close-btn" class="user-profiles-btn user-profiles-btn-primary">
                        Close
                    </button>
                </div>
                ${this.currentProfileHasEncryption() ? `
                <div class="user-profiles-safe-exit-section">
                    <hr class="user-profiles-divider-line">
                    <p class="user-profiles-safe-exit-hint">
                        🔐 This profile has encryption enabled. Use Safe Exit to encrypt your files and close ComfyUI properly.
                    </p>
                    <button id="safe-exit-btn" class="user-profiles-btn user-profiles-btn-safe-exit">
                        🔐 Safe Exit (Encrypt & Close)
                    </button>
                </div>
                ` : ''}
            </div>
        `;

        // Bind events
        this.modal.querySelectorAll('.switch-btn').forEach(btn => {
            btn.onclick = () => this.promptSwitchProfile(btn.dataset.profile, btn.dataset.hasPassword === 'true');
        });

        this.modal.querySelectorAll('.edit-btn').forEach(btn => {
            btn.onclick = () => this.showEditProfile(btn.dataset.profile);
        });

        this.modal.querySelectorAll('.delete-btn').forEach(btn => {
            btn.onclick = () => this.promptDeleteProfile(btn.dataset.profile);
        });

        this.modal.querySelector('#create-new-btn').onclick = () => {
            this.mode = 'create';
            this.renderModalContent();
        };

        this.modal.querySelector('#logout-btn').onclick = () => this.handleLogout();
        this.modal.querySelector('#close-btn').onclick = () => this.hideModal();

        // Safe exit button (only present if encryption is enabled)
        const safeExitBtn = this.modal.querySelector('#safe-exit-btn');
        if (safeExitBtn) {
            safeExitBtn.onclick = () => this.handleSafeExit();
        }
    }

    async handleLogin() {
        const profileSelect = this.modal.querySelector('#profile-select');
        const passwordInput = this.modal.querySelector('#profile-password');
        const errorDiv = this.modal.querySelector('#login-error');
        const loginBtn = this.modal.querySelector('#login-btn');

        const profileName = profileSelect.value;
        const password = passwordInput?.value || '';

        loginBtn.disabled = true;
        loginBtn.textContent = 'Logging in...';

        try {
            // First check if decryption is needed
            const countsResponse = await fetch(`/user-profiles/file-counts/login?profile_name=${encodeURIComponent(profileName)}`);
            const counts = await countsResponse.json();

            if (counts.encrypt_enabled && counts.total > 0) {
                // Hide login modal and show progress
                this.hideModal();
                this.showProgressModal('Decrypting Files', counts.total, 'decrypt');

                // Use SSE endpoint for progress updates
                const response = await fetch('/user-profiles/authenticate-progress', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ profile_name: profileName, password })
                });

                const reader = response.body.getReader();
                const decoder = new TextDecoder();

                let buffer = '';
                let result = null;

                while (true) {
                    const { done, value } = await reader.read();
                    if (done) break;

                    buffer += decoder.decode(value, { stream: true });
                    const lines = buffer.split('\n\n');
                    buffer = lines.pop() || '';

                    for (const line of lines) {
                        if (line.startsWith('data: ')) {
                            const data = JSON.parse(line.slice(6));

                            if (data.type === 'error') {
                                this.hideProgressModal();
                                this.showModal();
                                errorDiv.textContent = data.message;
                                errorDiv.style.display = 'block';
                                loginBtn.disabled = false;
                                loginBtn.textContent = 'Login';
                                return;
                            } else if (data.type === 'start') {
                                this.updateProgressModal(0, data.total, 'Starting decryption...');
                            } else if (data.type === 'progress') {
                                this.updateProgressModal(data.current, data.total, `Decrypting: ${data.filename}`);
                            } else if (data.type === 'decrypt_complete') {
                                this.updateProgressModal(data.decrypted, data.decrypted, 'Decryption complete!');
                            } else if (data.type === 'result') {
                                result = data;
                            }
                        }
                    }
                }

                this.hideProgressModal();

                if (result && result.success) {
                    this.isAuthenticated = true;
                    this.currentProfile = profileName;
                    this.showNotification(result.message || `Logged in as ${profileName}`, 'success');
                    setTimeout(() => location.reload(), 1000);
                } else if (result) {
                    this.showModal();
                    errorDiv.textContent = result.message || 'Login failed';
                    errorDiv.style.display = 'block';
                }
            } else {
                // No decryption needed, use simple authenticate
                const response = await fetch('/user-profiles/authenticate', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ profile_name: profileName, password })
                });

                const data = await response.json();

                if (data.success) {
                    this.isAuthenticated = true;
                    this.currentProfile = profileName;
                    this.hideModal();
                    this.showNotification(`Logged in as ${profileName}`, 'success');
                    location.reload();
                } else {
                    errorDiv.textContent = data.message;
                    errorDiv.style.display = 'block';
                }
            }
        } catch (error) {
            this.hideProgressModal();
            errorDiv.textContent = 'Connection error. Please try again.';
            errorDiv.style.display = 'block';
        }

        loginBtn.disabled = false;
        loginBtn.textContent = 'Login';
    }

    async handleCreateProfile() {
        const nameInput = this.modal.querySelector('#new-profile-name');
        const passwordInput = this.modal.querySelector('#new-profile-password');
        const confirmInput = this.modal.querySelector('#new-profile-password-confirm');
        const inputFolderInput = this.modal.querySelector('#new-input-folder');
        const outputFolderInput = this.modal.querySelector('#new-output-folder');
        const encryptCheckbox = this.modal.querySelector('#new-encrypt-folders');
        const errorDiv = this.modal.querySelector('#create-error');
        const createBtn = this.modal.querySelector('#create-btn');

        const name = nameInput.value.trim();
        const password = passwordInput.value;
        const confirmPassword = confirmInput.value;
        const inputFolder = inputFolderInput.value.trim();
        const outputFolder = outputFolderInput.value.trim();
        const encryptFolders = encryptCheckbox?.checked || false;

        // Validation
        if (!name) {
            errorDiv.textContent = 'Profile name is required';
            errorDiv.style.display = 'block';
            return;
        }

        if (encryptFolders && !password) {
            errorDiv.textContent = 'Encryption requires a password';
            errorDiv.style.display = 'block';
            return;
        }

        if (password !== confirmPassword) {
            errorDiv.textContent = 'Passwords do not match';
            errorDiv.style.display = 'block';
            return;
        }

        createBtn.disabled = true;
        createBtn.textContent = 'Creating...';

        try {
            const response = await fetch('/user-profiles/create', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    profile_name: name,
                    password: password,
                    input_folder: inputFolder,
                    output_folder: outputFolder,
                    encrypt_folders: encryptFolders
                })
            });

            const data = await response.json();

            if (data.success) {
                this.showNotification(`Profile "${name}" created successfully`, 'success');
                await this.fetchProfiles();
                this.mode = 'login';
                this.renderModalContent();
            } else {
                errorDiv.textContent = data.message;
                errorDiv.style.display = 'block';
            }
        } catch (error) {
            errorDiv.textContent = 'Connection error. Please try again.';
            errorDiv.style.display = 'block';
        }

        createBtn.disabled = false;
        createBtn.textContent = 'Create Profile';
    }

    promptSwitchProfile(profileName, hasPassword) {
        if (hasPassword) {
            const password = prompt(`Enter password for "${profileName}":`);
            if (password !== null) {
                this.switchProfile(profileName, password);
            }
        } else {
            this.switchProfile(profileName, '');
        }
    }

    async switchProfile(profileName, password) {
        try {
            const response = await fetch('/user-profiles/authenticate', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ profile_name: profileName, password })
            });

            const data = await response.json();

            if (data.success) {
                this.currentProfile = profileName;
                this.showNotification(`Switched to ${profileName}`, 'success');
                location.reload();
            } else {
                this.showNotification(data.message, 'error');
            }
        } catch (error) {
            this.showNotification('Connection error', 'error');
        }
    }

    showEditProfile(profileName) {
        const profile = this.profiles.find(p => p.name === profileName);
        if (!profile) return;

        this.modal.innerHTML = `
            <div class="user-profiles-header">
                <h2>✏️ Edit Profile: ${this.escapeHtml(profileName)}</h2>
                ${profile.encrypt_folders ? '<p class="user-profiles-encryption-badge" style="display: inline-block; margin-top: 8px;">🔐 Encryption Enabled</p>' : ''}
            </div>
            <div class="user-profiles-content">
                <div class="user-profiles-form">
                    <label for="edit-current-password">Current Password ${profile.has_password ? '*' : '(not set)'}</label>
                    <input type="password" id="edit-current-password"
                           class="user-profiles-input"
                           placeholder="${profile.has_password ? 'Enter current password to make changes' : 'Leave empty'}">

                    <label for="edit-new-password">New Password (leave empty to keep current)</label>
                    <input type="password" id="edit-new-password"
                           class="user-profiles-input"
                           placeholder="Enter new password or leave empty">

                    <label for="edit-input-folder">Input Folder</label>
                    <div class="user-profiles-folder-input-group">
                        <input type="text" id="edit-input-folder"
                               class="user-profiles-input"
                               value="${this.escapeHtml(profile.input_folder || '')}"
                               placeholder="Leave empty for default">
                        <button type="button" class="user-profiles-btn-browse" id="edit-browse-input-btn">Browse</button>
                    </div>
                    <small class="user-profiles-hint">Custom folder for input images</small>

                    <label for="edit-output-folder">Output Folder</label>
                    <div class="user-profiles-folder-input-group">
                        <input type="text" id="edit-output-folder"
                               class="user-profiles-input"
                               value="${this.escapeHtml(profile.output_folder || '')}"
                               placeholder="Leave empty for default">
                        <button type="button" class="user-profiles-btn-browse" id="edit-browse-output-btn">Browse</button>
                    </div>
                    <small class="user-profiles-hint">Custom folder for generated images</small>

                    <div class="user-profiles-checkbox-group">
                        <label class="user-profiles-checkbox-label">
                            <input type="checkbox" id="edit-encrypt-folders" ${profile.encrypt_folders ? 'checked' : ''}>
                            <span>🔐 Encrypt folders when logged out</span>
                        </label>
                        <small class="user-profiles-hint">Files will be encrypted when you logout. Requires password.</small>
                    </div>

                    <div id="edit-error" class="user-profiles-error" style="display: none;"></div>

                    <div class="user-profiles-btn-group">
                        <button id="edit-back-btn" class="user-profiles-btn user-profiles-btn-secondary">
                            ← Back
                        </button>
                        <button id="edit-save-btn" class="user-profiles-btn user-profiles-btn-primary">
                            Save Changes
                        </button>
                    </div>
                </div>
            </div>
        `;

        this.modal.querySelector('#edit-back-btn').onclick = () => {
            this.mode = 'manage';
            this.renderModalContent();
        };

        this.modal.querySelector('#edit-save-btn').onclick = () => this.handleUpdateProfile(profileName, profile);

        // Browse buttons for folder selection
        const editInputFolderInput = this.modal.querySelector('#edit-input-folder');
        const editOutputFolderInput = this.modal.querySelector('#edit-output-folder');

        this.modal.querySelector('#edit-browse-input-btn').onclick = () => {
            this.showFolderBrowser(editInputFolderInput, 'Select Input Folder');
        };

        this.modal.querySelector('#edit-browse-output-btn').onclick = () => {
            this.showFolderBrowser(editOutputFolderInput, 'Select Output Folder');
        };
    }

    async handleUpdateProfile(profileName, originalProfile) {
        const currentPassword = this.modal.querySelector('#edit-current-password').value;
        const newPassword = this.modal.querySelector('#edit-new-password').value;
        const inputFolder = this.modal.querySelector('#edit-input-folder').value.trim();
        const outputFolder = this.modal.querySelector('#edit-output-folder').value.trim();
        const encryptCheckbox = this.modal.querySelector('#edit-encrypt-folders');
        const encryptFolders = encryptCheckbox?.checked || false;
        const errorDiv = this.modal.querySelector('#edit-error');
        const saveBtn = this.modal.querySelector('#edit-save-btn');

        // Validation: encryption requires password
        if (encryptFolders && !originalProfile?.has_password && !newPassword) {
            errorDiv.textContent = 'Encryption requires a password. Please set a new password.';
            errorDiv.style.display = 'block';
            return;
        }

        saveBtn.disabled = true;
        saveBtn.textContent = 'Saving...';

        try {
            const body = {
                profile_name: profileName,
                current_password: currentPassword,
                input_folder: inputFolder,
                output_folder: outputFolder,
                encrypt_folders: encryptFolders
            };

            // Only include new_password if user entered something
            if (newPassword) {
                body.new_password = newPassword;
            }

            const response = await fetch('/user-profiles/update', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body)
            });

            const data = await response.json();

            if (data.success) {
                this.showNotification('Profile updated successfully', 'success');
                await this.fetchProfiles();
                this.mode = 'manage';
                this.renderModalContent();

                // If current profile was updated, reload to apply changes
                if (profileName === this.currentProfile) {
                    location.reload();
                }
            } else {
                errorDiv.textContent = data.message;
                errorDiv.style.display = 'block';
            }
        } catch (error) {
            errorDiv.textContent = 'Connection error. Please try again.';
            errorDiv.style.display = 'block';
        }

        saveBtn.disabled = false;
        saveBtn.textContent = 'Save Changes';
    }

    promptDeleteProfile(profileName) {
        const profile = this.profiles.find(p => p.name === profileName);
        if (!profile) return;

        const confirmMessage = `Are you sure you want to delete "${profileName}"?\nThis action cannot be undone.`;

        if (!confirm(confirmMessage)) return;

        if (profile.has_password) {
            const password = prompt(`Enter password for "${profileName}" to confirm deletion:`);
            if (password !== null) {
                this.deleteProfile(profileName, password);
            }
        } else {
            this.deleteProfile(profileName, '');
        }
    }

    async deleteProfile(profileName, password) {
        try {
            const response = await fetch('/user-profiles/delete', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ profile_name: profileName, password })
            });

            const data = await response.json();

            if (data.success) {
                this.showNotification(`Profile "${profileName}" deleted`, 'success');
                await this.fetchProfiles();
                this.renderModalContent();
            } else {
                this.showNotification(data.message, 'error');
            }
        } catch (error) {
            this.showNotification('Connection error', 'error');
        }
    }

    async handleLogout() {
        try {
            // First, check if we need to encrypt files
            const countsResponse = await fetch('/user-profiles/file-counts/logout');
            const counts = await countsResponse.json();

            if (counts.encrypt_enabled && counts.total > 0) {
                // Show progress modal for encryption
                this.showProgressModal('Encrypting Files', counts.total, 'encrypt');

                // Use SSE endpoint for progress updates
                const response = await fetch('/user-profiles/logout-progress', { method: 'POST' });
                const reader = response.body.getReader();
                const decoder = new TextDecoder();

                let buffer = '';
                let result = null;

                while (true) {
                    const { done, value } = await reader.read();
                    if (done) break;

                    buffer += decoder.decode(value, { stream: true });
                    const lines = buffer.split('\n\n');
                    buffer = lines.pop() || '';

                    for (const line of lines) {
                        if (line.startsWith('data: ')) {
                            const data = JSON.parse(line.slice(6));

                            if (data.type === 'start') {
                                this.updateProgressModal(0, data.total, 'Starting encryption...');
                            } else if (data.type === 'progress') {
                                this.updateProgressModal(data.current, data.total, `Encrypting: ${data.filename}`);
                            } else if (data.type === 'complete') {
                                this.updateProgressModal(data.encrypted, data.encrypted, 'Encryption complete!');
                            } else if (data.type === 'result') {
                                result = data;
                            }
                        }
                    }
                }

                this.hideProgressModal();

                this.isAuthenticated = false;
                this.currentProfile = null;

                if (result) {
                    this.showNotification(result.message || 'Logged out successfully', result.success ? 'success' : 'error');
                }

                setTimeout(() => location.reload(), 1500);
            } else {
                // No encryption needed, use simple logout
                const response = await fetch('/user-profiles/logout', { method: 'POST' });
                const data = await response.json();

                this.isAuthenticated = false;
                this.currentProfile = null;

                this.showNotification(data.message || 'Logged out successfully', data.success ? 'success' : 'error');
                setTimeout(() => location.reload(), 1500);
            }
        } catch (error) {
            this.hideProgressModal();
            this.showNotification('Logout failed: ' + error.message, 'error');
        }
    }

    currentProfileHasEncryption() {
        if (!this.currentProfile) return false;
        const profile = this.profiles.find(p => p.name === this.currentProfile);
        return profile?.encrypt_folders || false;
    }

    async handleSafeExit() {
        try {
            // Hide the manage modal
            this.hideModal();

            // Check if we need to encrypt files
            const countsResponse = await fetch('/user-profiles/file-counts/logout');
            const counts = await countsResponse.json();

            if (counts.encrypt_enabled && counts.total > 0) {
                // Show progress modal for encryption
                this.showProgressModal('Encrypting Files Before Exit', counts.total, 'encrypt');

                // Use SSE endpoint for progress updates
                const response = await fetch('/user-profiles/logout-progress', { method: 'POST' });
                const reader = response.body.getReader();
                const decoder = new TextDecoder();

                let buffer = '';

                while (true) {
                    const { done, value } = await reader.read();
                    if (done) break;

                    buffer += decoder.decode(value, { stream: true });
                    const lines = buffer.split('\n\n');
                    buffer = lines.pop() || '';

                    for (const line of lines) {
                        if (line.startsWith('data: ')) {
                            const data = JSON.parse(line.slice(6));

                            if (data.type === 'start') {
                                this.updateProgressModal(0, data.total, 'Starting encryption...');
                            } else if (data.type === 'progress') {
                                this.updateProgressModal(data.current, data.total, `Encrypting: ${data.filename}`);
                            } else if (data.type === 'complete') {
                                this.updateProgressModal(data.encrypted, data.encrypted, 'Encryption complete!');
                            }
                        }
                    }
                }

                // Mark as logged out
                this.isAuthenticated = false;

                // Update modal to show completion with close button
                if (this.progressOverlay) {
                    const header = this.progressOverlay.querySelector('.user-profiles-header h2');
                    const hint = this.progressOverlay.querySelector('.user-profiles-progress-hint');
                    if (header) header.textContent = '✅ Encryption Complete';
                    if (hint) {
                        hint.innerHTML = `
                            <strong>Your files have been encrypted!</strong><br>
                            <br>
                            <button id="close-window-btn" class="user-profiles-btn user-profiles-btn-primary" style="margin-top: 10px;">
                                Close Window
                            </button>
                            <p style="margin-top: 8px; font-size: 12px; opacity: 0.7;">
                                If the window doesn't close, you can safely close it manually.
                            </p>
                        `;

                        // Bind close button
                        const closeBtn = hint.querySelector('#close-window-btn');
                        if (closeBtn) {
                            closeBtn.onclick = () => {
                                window.close();
                                // If window.close() doesn't work (some browsers block it), show message
                                setTimeout(() => {
                                    if (!window.closed) {
                                        closeBtn.textContent = 'Close this tab/window manually';
                                        closeBtn.disabled = true;
                                    }
                                }, 500);
                            };
                        }
                    }
                }

            } else {
                // No encryption needed, just logout and allow close
                await fetch('/user-profiles/logout', { method: 'POST' });
                this.isAuthenticated = false;

                this.showNotification('Logged out. You can now safely close the window.', 'success');

                // Try to close window after a short delay
                setTimeout(() => {
                    window.close();
                }, 1000);
            }
        } catch (error) {
            this.hideProgressModal();
            this.showNotification('Safe exit failed: ' + error.message, 'error');
        }
    }

    showProgressModal(title, total, type = 'encrypt') {
        // Create progress overlay
        this.progressOverlay = document.createElement('div');
        this.progressOverlay.className = 'user-profiles-overlay';

        const icon = type === 'encrypt' ? '🔐' : '🔓';

        this.progressOverlay.innerHTML = `
            <div class="user-profiles-modal user-profiles-progress-modal">
                <div class="user-profiles-header">
                    <h2>${icon} ${title}</h2>
                    <p id="progress-status">Preparing...</p>
                </div>
                <div class="user-profiles-progress-container">
                    <div class="user-profiles-progress-bar">
                        <div class="user-profiles-progress-fill" id="progress-fill" style="width: 0%"></div>
                    </div>
                    <div class="user-profiles-progress-text">
                        <span id="progress-current">0</span> / <span id="progress-total">${total}</span> files
                    </div>
                </div>
                <p class="user-profiles-progress-hint">Please wait...</p>
            </div>
        `;

        document.body.appendChild(this.progressOverlay);
    }

    updateProgressModal(current, total, status) {
        if (!this.progressOverlay) return;

        const percentage = total > 0 ? Math.round((current / total) * 100) : 0;

        const fill = this.progressOverlay.querySelector('#progress-fill');
        const currentSpan = this.progressOverlay.querySelector('#progress-current');
        const totalSpan = this.progressOverlay.querySelector('#progress-total');
        const statusP = this.progressOverlay.querySelector('#progress-status');

        if (fill) fill.style.width = `${percentage}%`;
        if (currentSpan) currentSpan.textContent = current;
        if (totalSpan) totalSpan.textContent = total;
        if (statusP) statusP.textContent = status;
    }

    hideProgressModal() {
        if (this.progressOverlay) {
            this.progressOverlay.remove();
            this.progressOverlay = null;
        }
    }

    showNotification(message, type = 'info') {
        const notification = document.createElement('div');
        notification.className = `user-profiles-notification user-profiles-notification-${type}`;
        notification.textContent = message;
        document.body.appendChild(notification);

        setTimeout(() => {
            notification.classList.add('fade-out');
            setTimeout(() => notification.remove(), 300);
        }, 3000);
    }

    // Folder Browser
    async showFolderBrowser(inputElement, title = 'Select Folder') {
        this.folderBrowserCallback = (path) => {
            inputElement.value = path;
        };

        // Create browser overlay
        this.folderBrowserOverlay = document.createElement('div');
        this.folderBrowserOverlay.className = 'user-profiles-folder-browser';
        this.folderBrowserOverlay.innerHTML = `
            <div class="user-profiles-folder-browser-modal">
                <div class="user-profiles-folder-browser-header">
                    <h3>📁 ${title}</h3>
                    <button class="user-profiles-folder-browser-close">&times;</button>
                </div>
                <div class="user-profiles-folder-browser-path" id="folder-current-path">Loading...</div>
                <div class="user-profiles-folder-browser-list" id="folder-list">
                    <div class="user-profiles-folder-browser-loading">Loading...</div>
                </div>
                <div class="user-profiles-folder-browser-actions">
                    <button class="user-profiles-btn user-profiles-btn-secondary" id="folder-cancel-btn">Cancel</button>
                    <button class="user-profiles-btn user-profiles-btn-primary" id="folder-select-btn">Select This Folder</button>
                </div>
            </div>
        `;

        document.body.appendChild(this.folderBrowserOverlay);

        // Bind events
        this.folderBrowserOverlay.querySelector('.user-profiles-folder-browser-close').onclick = () => this.closeFolderBrowser();
        this.folderBrowserOverlay.querySelector('#folder-cancel-btn').onclick = () => this.closeFolderBrowser();
        this.folderBrowserOverlay.querySelector('#folder-select-btn').onclick = () => this.selectCurrentFolder();

        // Close on backdrop click
        this.folderBrowserOverlay.onclick = (e) => {
            if (e.target === this.folderBrowserOverlay) {
                this.closeFolderBrowser();
            }
        };

        // Load initial path (use current value or root)
        const initialPath = inputElement.value || '';
        await this.loadFolderContents(initialPath);
    }

    async loadFolderContents(path = '') {
        const listEl = this.folderBrowserOverlay.querySelector('#folder-list');
        const pathEl = this.folderBrowserOverlay.querySelector('#folder-current-path');

        listEl.innerHTML = '<div class="user-profiles-folder-browser-loading">Loading...</div>';

        try {
            const url = `/user-profiles/browse-folders${path ? `?path=${encodeURIComponent(path)}` : ''}`;
            const response = await fetch(url);
            const data = await response.json();

            if (data.error) {
                listEl.innerHTML = `<div class="user-profiles-folder-browser-empty">Error: ${this.escapeHtml(data.error)}</div>`;
                return;
            }

            this.currentFolderPath = data.current_path || '';
            pathEl.textContent = this.currentFolderPath || '(Select a drive)';

            if (data.items.length === 0) {
                listEl.innerHTML = '<div class="user-profiles-folder-browser-empty">No subfolders found</div>';
                return;
            }

            listEl.innerHTML = data.items.map(item => `
                <div class="user-profiles-folder-browser-item ${item.name === '..' ? 'parent' : ''}"
                     data-path="${this.escapeHtml(item.path)}">
                    <span class="user-profiles-folder-browser-item-icon">${item.name === '..' ? '⬆️' : '📁'}</span>
                    <span class="user-profiles-folder-browser-item-name">${this.escapeHtml(item.name)}</span>
                </div>
            `).join('');

            // Bind click events to items
            listEl.querySelectorAll('.user-profiles-folder-browser-item').forEach(item => {
                item.onclick = () => this.loadFolderContents(item.dataset.path);
            });

        } catch (error) {
            listEl.innerHTML = `<div class="user-profiles-folder-browser-empty">Error loading folders: ${error.message}</div>`;
        }
    }

    selectCurrentFolder() {
        if (this.currentFolderPath && this.folderBrowserCallback) {
            this.folderBrowserCallback(this.currentFolderPath);
        }
        this.closeFolderBrowser();
    }

    closeFolderBrowser() {
        if (this.folderBrowserOverlay) {
            this.folderBrowserOverlay.remove();
            this.folderBrowserOverlay = null;
        }
        this.folderBrowserCallback = null;
        this.currentFolderPath = '';
    }

    escapeHtml(text) {
        const div = document.createElement('div');
        div.textContent = text;
        return div.innerHTML;
    }
}

// Initialize when app is ready
console.log("[User Profiles] Registering extension...");
app.registerExtension({
    name: 'ComfyUI.UserProfiles',
    async setup() {
        console.log("[User Profiles] Extension setup starting...");
        try {
            const manager = new UserProfilesManager();
            await manager.init();

            // Make available globally for debugging
            window.userProfilesManager = manager;
            console.log("[User Profiles] Extension setup complete!");
        } catch (error) {
            console.error("[User Profiles] Setup error:", error);
        }
    }
});
console.log("[User Profiles] Extension registered!");
