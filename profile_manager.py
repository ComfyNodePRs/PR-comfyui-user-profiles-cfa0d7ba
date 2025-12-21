"""
Profile Manager - Handles profile storage, authentication, and folder management.
"""

import os
import json
import hashlib
import secrets
import base64
import folder_paths

from .encryption import (
    ENCRYPTION_AVAILABLE,
    encrypt_folder,
    decrypt_folder,
    encrypt_folder_with_progress,
    decrypt_folder_with_progress,
    count_encryptable_files,
    count_decryptable_files,
    is_folder_encrypted,
    get_encryption_status,
    generate_salt
)


class ProfileManager:
    def __init__(self):
        self.config_dir = os.path.join(folder_paths.get_user_directory(), "user_profiles")
        self.config_file = os.path.join(self.config_dir, "profiles.json")
        self.current_profile = None
        self.current_password = None  # Keep password in memory for re-encryption on logout
        self.is_authenticated = False
        self._original_input_dir = folder_paths.get_input_directory()
        self._original_output_dir = folder_paths.get_output_directory()

        # Ensure config directory exists
        os.makedirs(self.config_dir, exist_ok=True)

        # Debug: Print config path
        print(f"\033[94m[User Profiles] Config directory: {self.config_dir}\033[0m")
        print(f"\033[94m[User Profiles] Config file: {self.config_file}\033[0m")

        # Load or create config
        self._load_config()

    def _load_config(self):
        """Load profiles configuration from file."""
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    self.config = json.load(f)
                profile_count = len(self.config.get("profiles", {}))
                profile_names = list(self.config.get("profiles", {}).keys())
                print(f"\033[92m[User Profiles] Loaded {profile_count} profiles: {profile_names}\033[0m")
            except (json.JSONDecodeError, IOError) as e:
                print(f"\033[91m[User Profiles] Error loading config: {e}\033[0m")
                self.config = {"profiles": {}}
        else:
            print(f"\033[93m[User Profiles] No config file found, creating new one\033[0m")
            self.config = {"profiles": {}}
            self._save_config()

    def _save_config(self):
        """Save profiles configuration to file with atomic write and backup."""
        import shutil
        import tempfile

        # Create backup of existing config
        backup_file = self.config_file + ".backup"
        if os.path.exists(self.config_file):
            try:
                shutil.copy2(self.config_file, backup_file)
            except Exception as e:
                print(f"\033[93m[User Profiles] Warning: Could not create backup: {e}\033[0m")

        # Write to temporary file first (atomic write)
        temp_file = None
        try:
            # Create temp file in same directory for atomic rename
            fd, temp_file = tempfile.mkstemp(
                suffix='.json.tmp',
                dir=self.config_dir
            )
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, indent=2)

            # Atomic rename (on Windows, need to remove target first)
            if os.path.exists(self.config_file):
                os.remove(self.config_file)
            os.rename(temp_file, self.config_file)
            temp_file = None  # Successfully renamed, don't delete in finally

            print(f"\033[92m[User Profiles] Config saved successfully\033[0m")

        except Exception as e:
            print(f"\033[91m[User Profiles] Error saving config: {e}\033[0m")
            # Try to restore from backup
            if os.path.exists(backup_file):
                try:
                    shutil.copy2(backup_file, self.config_file)
                    print(f"\033[93m[User Profiles] Restored config from backup\033[0m")
                    # Reload config from restored file
                    self._load_config()
                except Exception as restore_error:
                    print(f"\033[91m[User Profiles] Failed to restore backup: {restore_error}\033[0m")
            raise
        finally:
            # Clean up temp file if it still exists (write failed)
            if temp_file and os.path.exists(temp_file):
                try:
                    os.remove(temp_file)
                except:
                    pass

    def _hash_password(self, password: str, salt: str = None) -> tuple:
        """Hash password with salt using SHA-256."""
        if salt is None:
            salt = secrets.token_hex(32)

        # Hash the password with salt
        password_hash = hashlib.sha256(
            (password + salt).encode('utf-8')
        ).hexdigest()

        return password_hash, salt

    def _verify_password(self, password: str, stored_hash: str, salt: str) -> bool:
        """Verify password against stored hash."""
        if not stored_hash:  # Empty password
            return password == ""

        computed_hash, _ = self._hash_password(password, salt)
        return secrets.compare_digest(computed_hash, stored_hash)

    def list_profiles(self) -> list:
        """List all profiles (without sensitive data)."""
        profiles = []
        for name, data in self.config.get("profiles", {}).items():
            profiles.append({
                "name": name,
                "has_password": bool(data.get("password_hash")),
                "encrypt_folders": data.get("encrypt_folders", False),
                "input_folder": data.get("input_folder", ""),
                "output_folder": data.get("output_folder", "")
            })
        return profiles

    def get_profile_info(self, profile_name: str) -> dict:
        """Get profile info without sensitive data."""
        profile = self.config.get("profiles", {}).get(profile_name)
        if profile:
            return {
                "name": profile_name,
                "has_password": bool(profile.get("password_hash")),
                "encrypt_folders": profile.get("encrypt_folders", False),
                "input_folder": profile.get("input_folder", ""),
                "output_folder": profile.get("output_folder", "")
            }
        return None

    def create_profile(self, name: str, password: str = "", input_folder: str = "",
                      output_folder: str = "", encrypt_folders: bool = False) -> tuple:
        """Create a new profile."""
        if not name or not name.strip():
            return False, "Profile name cannot be empty"

        name = name.strip()

        if name in self.config.get("profiles", {}):
            return False, f"Profile '{name}' already exists"

        # Encryption requires a password
        if encrypt_folders and not password:
            return False, "Encryption requires a password"

        if encrypt_folders and not ENCRYPTION_AVAILABLE:
            return False, "Encryption not available. Install cryptography: pip install cryptography"

        # Validate folders exist or can be created
        if input_folder:
            input_folder = os.path.abspath(input_folder)
            try:
                os.makedirs(input_folder, exist_ok=True)
            except OSError as e:
                return False, f"Cannot create input folder: {e}"

        if output_folder:
            output_folder = os.path.abspath(output_folder)
            try:
                os.makedirs(output_folder, exist_ok=True)
            except OSError as e:
                return False, f"Cannot create output folder: {e}"

        # Hash password if provided
        password_hash = ""
        salt = ""
        if password:
            password_hash, salt = self._hash_password(password)

        # Generate encryption salt if encryption is enabled
        encryption_salt = ""
        if encrypt_folders:
            encryption_salt = base64.b64encode(generate_salt()).decode('utf-8')

        # Create profile
        if "profiles" not in self.config:
            self.config["profiles"] = {}

        self.config["profiles"][name] = {
            "password_hash": password_hash,
            "salt": salt,
            "input_folder": input_folder,
            "output_folder": output_folder,
            "encrypt_folders": encrypt_folders,
            "encryption_salt": encryption_salt
        }

        self._save_config()
        return True, f"Profile '{name}' created successfully"

    def authenticate(self, profile_name: str, password: str = "") -> tuple:
        """Authenticate and activate a profile."""
        profile = self.config.get("profiles", {}).get(profile_name)

        if not profile:
            return False, f"Profile '{profile_name}' not found"

        # Verify password
        stored_hash = profile.get("password_hash", "")
        salt = profile.get("salt", "")

        if not self._verify_password(password, stored_hash, salt):
            return False, "Incorrect password"

        # Decrypt folders if encryption is enabled
        if profile.get("encrypt_folders") and profile.get("encryption_salt"):
            encryption_salt = base64.b64decode(profile["encryption_salt"])

            input_folder = profile.get("input_folder", "")
            output_folder = profile.get("output_folder", "")

            # Decrypt input folder
            if input_folder and os.path.isdir(input_folder):
                success, errors = decrypt_folder(input_folder, password, encryption_salt)
                if success > 0:
                    print(f"\033[92m[User Profiles] Decrypted {success} files in input folder\033[0m")
                if errors > 0:
                    print(f"\033[91m[User Profiles] Failed to decrypt {errors} files in input folder\033[0m")

            # Decrypt output folder
            if output_folder and os.path.isdir(output_folder):
                success, errors = decrypt_folder(output_folder, password, encryption_salt)
                if success > 0:
                    print(f"\033[92m[User Profiles] Decrypted {success} files in output folder\033[0m")
                if errors > 0:
                    print(f"\033[91m[User Profiles] Failed to decrypt {errors} files in output folder\033[0m")

        # Activate profile
        self.current_profile = profile_name
        self.current_password = password  # Store for logout encryption
        self.is_authenticated = True

        # Update folder paths
        self._apply_folder_paths(profile)

        return True, f"Logged in as '{profile_name}'"

    def _apply_folder_paths(self, profile: dict):
        """Apply the profile's folder paths to ComfyUI."""
        input_folder = profile.get("input_folder", "")
        output_folder = profile.get("output_folder", "")

        if input_folder and os.path.isdir(input_folder):
            folder_paths.set_input_directory(input_folder)
            print(f"\033[94m[User Profiles] Input folder set to: {input_folder}\033[0m")
        else:
            folder_paths.set_input_directory(self._original_input_dir)

        if output_folder and os.path.isdir(output_folder):
            folder_paths.set_output_directory(output_folder)
            print(f"\033[94m[User Profiles] Output folder set to: {output_folder}\033[0m")
        else:
            folder_paths.set_output_directory(self._original_output_dir)

    def update_profile(self, profile_name: str, current_password: str = "",
                      new_password: str = None, input_folder: str = None,
                      output_folder: str = None, encrypt_folders: bool = None) -> tuple:
        """Update an existing profile."""
        profile = self.config.get("profiles", {}).get(profile_name)

        if not profile:
            return False, f"Profile '{profile_name}' not found"

        # Verify current password
        stored_hash = profile.get("password_hash", "")
        salt = profile.get("salt", "")

        if not self._verify_password(current_password, stored_hash, salt):
            return False, "Incorrect password"

        # Update password if provided
        if new_password is not None:
            if new_password:
                profile["password_hash"], profile["salt"] = self._hash_password(new_password)
            else:
                profile["password_hash"] = ""
                profile["salt"] = ""
                # Disable encryption if password is removed
                if profile.get("encrypt_folders"):
                    profile["encrypt_folders"] = False
                    profile["encryption_salt"] = ""

        # Update encryption setting
        if encrypt_folders is not None:
            if encrypt_folders and not profile.get("password_hash"):
                return False, "Encryption requires a password"
            if encrypt_folders and not ENCRYPTION_AVAILABLE:
                return False, "Encryption not available. Install cryptography: pip install cryptography"

            profile["encrypt_folders"] = encrypt_folders
            if encrypt_folders and not profile.get("encryption_salt"):
                profile["encryption_salt"] = base64.b64encode(generate_salt()).decode('utf-8')

        # Update input folder if provided
        if input_folder is not None:
            if input_folder:
                input_folder = os.path.abspath(input_folder)
                try:
                    os.makedirs(input_folder, exist_ok=True)
                except OSError as e:
                    return False, f"Cannot create input folder: {e}"
            profile["input_folder"] = input_folder

        # Update output folder if provided
        if output_folder is not None:
            if output_folder:
                output_folder = os.path.abspath(output_folder)
                try:
                    os.makedirs(output_folder, exist_ok=True)
                except OSError as e:
                    return False, f"Cannot create output folder: {e}"
            profile["output_folder"] = output_folder

        self._save_config()

        # If this is the current profile, reapply paths
        if self.current_profile == profile_name:
            self._apply_folder_paths(profile)

        return True, f"Profile '{profile_name}' updated successfully"

    def delete_profile(self, profile_name: str, password: str = "") -> tuple:
        """Delete a profile."""
        profile = self.config.get("profiles", {}).get(profile_name)

        if not profile:
            return False, f"Profile '{profile_name}' not found"

        # Verify password
        stored_hash = profile.get("password_hash", "")
        salt = profile.get("salt", "")

        if not self._verify_password(password, stored_hash, salt):
            return False, "Incorrect password"

        # Cannot delete current profile while logged in
        if self.current_profile == profile_name and self.is_authenticated:
            return False, "Cannot delete the currently active profile. Please logout first."

        del self.config["profiles"][profile_name]
        self._save_config()

        return True, f"Profile '{profile_name}' deleted successfully"

    def logout(self) -> tuple:
        """Logout from current profile, encrypt folders if enabled, and restore default paths."""
        if self.current_profile and self.is_authenticated:
            profile = self.config.get("profiles", {}).get(self.current_profile)

            # Debug logging
            print(f"\033[94m[User Profiles] Logout debug - Profile: {self.current_profile}\033[0m")
            print(f"\033[94m[User Profiles] Logout debug - encrypt_folders: {profile.get('encrypt_folders') if profile else 'N/A'}\033[0m")
            print(f"\033[94m[User Profiles] Logout debug - has encryption_salt: {bool(profile.get('encryption_salt')) if profile else False}\033[0m")
            print(f"\033[94m[User Profiles] Logout debug - has password in memory: {bool(self.current_password)}\033[0m")
            print(f"\033[94m[User Profiles] Logout debug - ENCRYPTION_AVAILABLE: {ENCRYPTION_AVAILABLE}\033[0m")

            # Encrypt folders if encryption is enabled
            if profile and profile.get("encrypt_folders") and profile.get("encryption_salt") and self.current_password:
                encryption_salt = base64.b64decode(profile["encryption_salt"])

                input_folder = profile.get("input_folder", "")
                output_folder = profile.get("output_folder", "")

                total_encrypted = 0
                total_errors = 0

                # Encrypt input folder
                if input_folder and os.path.isdir(input_folder):
                    success, errors = encrypt_folder(input_folder, self.current_password, encryption_salt)
                    total_encrypted += success
                    total_errors += errors

                # Encrypt output folder
                if output_folder and os.path.isdir(output_folder):
                    success, errors = encrypt_folder(output_folder, self.current_password, encryption_salt)
                    total_encrypted += success
                    total_errors += errors

                if total_encrypted > 0:
                    print(f"\033[92m[User Profiles] Encrypted {total_encrypted} files on logout\033[0m")
                if total_errors > 0:
                    print(f"\033[91m[User Profiles] Failed to encrypt {total_errors} files\033[0m")

                self.current_profile = None
                self.current_password = None
                self.is_authenticated = False

                # Restore original paths
                folder_paths.set_input_directory(self._original_input_dir)
                folder_paths.set_output_directory(self._original_output_dir)

                print("\033[93m[User Profiles] Logged out, restored default folders\033[0m")

                if total_errors > 0:
                    return False, f"Logged out. Encrypted {total_encrypted} files, {total_errors} errors"
                elif total_encrypted > 0:
                    return True, f"Logged out. Encrypted {total_encrypted} files"
                else:
                    return True, "Logged out (no files to encrypt)"

        self.current_profile = None
        self.current_password = None
        self.is_authenticated = False

        # Restore original paths
        folder_paths.set_input_directory(self._original_input_dir)
        folder_paths.set_output_directory(self._original_output_dir)

        print("\033[93m[User Profiles] Logged out, restored default folders\033[0m")
        return True, "Logged out successfully"

    def get_current_input_folder(self) -> str:
        """Get the current input folder path."""
        return folder_paths.get_input_directory()

    def get_current_output_folder(self) -> str:
        """Get the current output folder path."""
        return folder_paths.get_output_directory()

    def get_encryption_status(self, profile_name: str) -> dict:
        """Get encryption status for a profile's folders."""
        profile = self.config.get("profiles", {}).get(profile_name)
        if not profile:
            return {"enabled": False, "available": ENCRYPTION_AVAILABLE}

        result = {
            "enabled": profile.get("encrypt_folders", False),
            "available": ENCRYPTION_AVAILABLE,
            "input_folder": get_encryption_status(profile.get("input_folder", "")),
            "output_folder": get_encryption_status(profile.get("output_folder", ""))
        }

        return result

    def get_file_counts_for_logout(self) -> dict:
        """Get count of files that will be encrypted on logout."""
        if not self.current_profile or not self.is_authenticated:
            return {"total": 0, "encrypt_enabled": False}

        profile = self.config.get("profiles", {}).get(self.current_profile)
        if not profile or not profile.get("encrypt_folders"):
            return {"total": 0, "encrypt_enabled": False}

        input_folder = profile.get("input_folder", "")
        output_folder = profile.get("output_folder", "")

        input_count = count_encryptable_files(input_folder) if input_folder else 0
        output_count = count_encryptable_files(output_folder) if output_folder else 0

        return {
            "total": input_count + output_count,
            "input_count": input_count,
            "output_count": output_count,
            "encrypt_enabled": True
        }

    def get_file_counts_for_login(self, profile_name: str) -> dict:
        """Get count of files that will be decrypted on login."""
        profile = self.config.get("profiles", {}).get(profile_name)
        if not profile or not profile.get("encrypt_folders"):
            return {"total": 0, "encrypt_enabled": False}

        input_folder = profile.get("input_folder", "")
        output_folder = profile.get("output_folder", "")

        input_count = count_decryptable_files(input_folder) if input_folder else 0
        output_count = count_decryptable_files(output_folder) if output_folder else 0

        return {
            "total": input_count + output_count,
            "input_count": input_count,
            "output_count": output_count,
            "encrypt_enabled": True
        }

    def logout_with_progress(self, progress_callback=None):
        """
        Logout with progress reporting for encryption.
        Yields progress updates as dicts, final yield contains result.
        """
        from .encryption import encrypt_file, ENCRYPTED_EXTENSION, ENCRYPTABLE_EXTENSIONS
        from pathlib import Path

        if not self.current_profile or not self.is_authenticated:
            yield {"type": "result", "success": True, "message": "Logged out successfully"}
            return

        profile = self.config.get("profiles", {}).get(self.current_profile)

        # Check if encryption should happen
        should_encrypt = (
            profile and
            profile.get("encrypt_folders") and
            profile.get("encryption_salt") and
            self.current_password
        )

        if should_encrypt:
            encryption_salt = base64.b64decode(profile["encryption_salt"])
            input_folder = profile.get("input_folder", "")
            output_folder = profile.get("output_folder", "")

            # Collect all files to encrypt
            files_to_encrypt = []

            for folder in [input_folder, output_folder]:
                if folder and os.path.isdir(folder):
                    for root, dirs, files in os.walk(folder):
                        for filename in files:
                            if filename.endswith(ENCRYPTED_EXTENSION):
                                continue
                            ext = Path(filename).suffix.lower()
                            if ext in ENCRYPTABLE_EXTENSIONS:
                                files_to_encrypt.append(os.path.join(root, filename))

            total_files = len(files_to_encrypt)
            yield {"type": "start", "total": total_files, "phase": "encrypting"}

            total_encrypted = 0
            total_errors = 0

            for i, file_path in enumerate(files_to_encrypt):
                filename = os.path.basename(file_path)
                yield {"type": "progress", "current": i + 1, "total": total_files, "filename": filename}

                if encrypt_file(file_path, self.current_password, encryption_salt):
                    total_encrypted += 1
                else:
                    total_errors += 1

            yield {"type": "complete", "encrypted": total_encrypted, "errors": total_errors}

            # Clean up and restore
            self.current_profile = None
            self.current_password = None
            self.is_authenticated = False
            folder_paths.set_input_directory(self._original_input_dir)
            folder_paths.set_output_directory(self._original_output_dir)

            if total_errors > 0:
                yield {"type": "result", "success": False, "message": f"Logged out. Encrypted {total_encrypted} files, {total_errors} errors"}
            elif total_encrypted > 0:
                yield {"type": "result", "success": True, "message": f"Logged out. Encrypted {total_encrypted} files"}
            else:
                yield {"type": "result", "success": True, "message": "Logged out (no files to encrypt)"}
        else:
            # No encryption needed
            self.current_profile = None
            self.current_password = None
            self.is_authenticated = False
            folder_paths.set_input_directory(self._original_input_dir)
            folder_paths.set_output_directory(self._original_output_dir)
            yield {"type": "result", "success": True, "message": "Logged out successfully"}

    def authenticate_with_progress(self, profile_name: str, password: str = ""):
        """
        Authenticate with progress reporting for decryption.
        Yields progress updates as dicts.
        """
        from .encryption import decrypt_file, ENCRYPTED_EXTENSION

        profile = self.config.get("profiles", {}).get(profile_name)

        if not profile:
            yield {"type": "error", "message": f"Profile '{profile_name}' not found"}
            return

        # Verify password
        stored_hash = profile.get("password_hash", "")
        salt = profile.get("salt", "")

        if not self._verify_password(password, stored_hash, salt):
            yield {"type": "error", "message": "Incorrect password"}
            return

        # Check if decryption is needed
        should_decrypt = profile.get("encrypt_folders") and profile.get("encryption_salt")

        if should_decrypt:
            encryption_salt = base64.b64decode(profile["encryption_salt"])
            input_folder = profile.get("input_folder", "")
            output_folder = profile.get("output_folder", "")

            # Collect all files to decrypt
            files_to_decrypt = []

            for folder in [input_folder, output_folder]:
                if folder and os.path.isdir(folder):
                    for root, dirs, files in os.walk(folder):
                        for filename in files:
                            if filename.endswith(ENCRYPTED_EXTENSION):
                                files_to_decrypt.append(os.path.join(root, filename))

            total_files = len(files_to_decrypt)
            yield {"type": "start", "total": total_files, "phase": "decrypting"}

            total_decrypted = 0
            total_errors = 0

            for i, file_path in enumerate(files_to_decrypt):
                filename = os.path.basename(file_path)
                yield {"type": "progress", "current": i + 1, "total": total_files, "filename": filename}

                if decrypt_file(file_path, password, encryption_salt):
                    total_decrypted += 1
                else:
                    total_errors += 1

            yield {"type": "decrypt_complete", "decrypted": total_decrypted, "errors": total_errors}

        # Activate profile
        self.current_profile = profile_name
        self.current_password = password
        self.is_authenticated = True
        self._apply_folder_paths(profile)

        yield {"type": "result", "success": True, "message": f"Logged in as '{profile_name}'", "profile": self.get_profile_info(profile_name)}
