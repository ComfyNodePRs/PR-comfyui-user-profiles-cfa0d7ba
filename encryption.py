"""
ComfyUI User Profiles - File Encryption Module
Provides file encryption/decryption using Fernet (AES-128-CBC).
"""

import os
import base64
import hashlib

# Try to import cryptography, but make it optional
try:
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    ENCRYPTION_AVAILABLE = True
except ImportError:
    ENCRYPTION_AVAILABLE = False
    print("\033[93m[User Profiles] cryptography module not installed. Encryption features disabled.\033[0m")
    print("\033[93m[User Profiles] Install with: pip install cryptography\033[0m")

# File extension for encrypted files
ENCRYPTED_EXTENSION = ".encrypted"

# File extensions that should be encrypted (images, videos, common outputs)
ENCRYPTABLE_EXTENSIONS = {
    '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.tiff', '.tif',
    '.mp4', '.avi', '.mov', '.mkv', '.webm', '.flv',
    '.mp3', '.wav', '.flac', '.ogg', '.aac',
    '.psd', '.svg', '.ai', '.eps',
    '.json', '.yaml', '.yml', '.txt', '.csv',
    '.safetensors', '.pt', '.pth', '.ckpt', '.bin'
}


def generate_salt() -> bytes:
    """Generate a random salt for encryption key derivation. Returns raw bytes."""
    return os.urandom(16)


def derive_key(password: str, salt: bytes) -> bytes:
    """Derive an encryption key from password and salt using PBKDF2."""
    if not ENCRYPTION_AVAILABLE:
        raise RuntimeError("Encryption not available - cryptography module not installed")

    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=100000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(password.encode('utf-8')))
    return key


def encrypt_file(file_path: str, password: str, salt: bytes) -> bool:
    """Encrypt a single file in place. Salt should be raw bytes."""
    if not ENCRYPTION_AVAILABLE:
        return False

    try:
        key = derive_key(password, salt)
        fernet = Fernet(key)

        with open(file_path, 'rb') as f:
            data = f.read()

        encrypted_data = fernet.encrypt(data)
        encrypted_path = file_path + ENCRYPTED_EXTENSION

        with open(encrypted_path, 'wb') as f:
            f.write(encrypted_data)

        # Remove original file after successful encryption
        os.remove(file_path)
        return True
    except Exception as e:
        print(f"\033[91m[User Profiles] Error encrypting {file_path}: {e}\033[0m")
        return False


def decrypt_file(encrypted_path: str, password: str, salt: bytes) -> bool:
    """Decrypt a single file in place. Salt should be raw bytes."""
    if not ENCRYPTION_AVAILABLE:
        return False

    try:
        key = derive_key(password, salt)
        fernet = Fernet(key)

        with open(encrypted_path, 'rb') as f:
            encrypted_data = f.read()

        decrypted_data = fernet.decrypt(encrypted_data)

        # Remove the .encrypted extension
        original_path = encrypted_path[:-len(ENCRYPTED_EXTENSION)]

        with open(original_path, 'wb') as f:
            f.write(decrypted_data)

        # Remove encrypted file after successful decryption
        os.remove(encrypted_path)
        return True
    except Exception as e:
        print(f"\033[91m[User Profiles] Error decrypting {encrypted_path}: {e}\033[0m")
        return False


def count_encryptable_files(folder_path: str) -> int:
    """Count files that can be encrypted in a folder."""
    if not folder_path or not os.path.exists(folder_path):
        return 0

    count = 0
    for root, dirs, files in os.walk(folder_path):
        for file in files:
            if not file.endswith(ENCRYPTED_EXTENSION):
                count += 1
    return count


def count_decryptable_files(folder_path: str) -> int:
    """Count encrypted files that can be decrypted in a folder."""
    if not folder_path or not os.path.exists(folder_path):
        return 0

    count = 0
    for root, dirs, files in os.walk(folder_path):
        for file in files:
            if file.endswith(ENCRYPTED_EXTENSION):
                count += 1
    return count


def encrypt_folder(folder_path: str, password: str, salt: bytes) -> tuple:
    """
    Encrypt all files in a folder recursively.
    Returns (success_count, error_count). Salt should be raw bytes.
    """
    if not ENCRYPTION_AVAILABLE:
        return (0, 0)

    if not folder_path or not os.path.exists(folder_path):
        return (0, 0)

    success_count = 0
    error_count = 0

    for root, dirs, files in os.walk(folder_path):
        for file in files:
            # Skip already encrypted files
            if file.endswith(ENCRYPTED_EXTENSION):
                continue

            file_path = os.path.join(root, file)
            if encrypt_file(file_path, password, salt):
                success_count += 1
            else:
                error_count += 1

    return (success_count, error_count)


def decrypt_folder(folder_path: str, password: str, salt: bytes) -> tuple:
    """
    Decrypt all encrypted files in a folder recursively.
    Returns (success_count, error_count). Salt should be raw bytes.
    """
    if not ENCRYPTION_AVAILABLE:
        return (0, 0)

    if not folder_path or not os.path.exists(folder_path):
        return (0, 0)

    success_count = 0
    error_count = 0

    for root, dirs, files in os.walk(folder_path):
        for file in files:
            # Only decrypt encrypted files
            if not file.endswith(ENCRYPTED_EXTENSION):
                continue

            file_path = os.path.join(root, file)
            if decrypt_file(file_path, password, salt):
                success_count += 1
            else:
                error_count += 1

    return (success_count, error_count)


def encrypt_folder_with_progress(folder_path: str, password: str, salt: bytes):
    """
    Encrypt all files in a folder with progress updates.
    Yields progress dictionaries. Salt should be raw bytes.
    """
    if not ENCRYPTION_AVAILABLE:
        yield {"type": "error", "message": "Encryption not available"}
        return

    if not folder_path or not os.path.exists(folder_path):
        yield {"type": "complete", "success": 0, "errors": 0}
        return

    # Collect all files first
    files_to_encrypt = []
    for root, dirs, files in os.walk(folder_path):
        for file in files:
            if not file.endswith(ENCRYPTED_EXTENSION):
                files_to_encrypt.append(os.path.join(root, file))

    total = len(files_to_encrypt)
    if total == 0:
        yield {"type": "complete", "success": 0, "errors": 0}
        return

    yield {"type": "start", "total": total, "action": "encrypting"}

    success_count = 0
    error_count = 0

    for i, file_path in enumerate(files_to_encrypt):
        filename = os.path.basename(file_path)
        yield {
            "type": "progress",
            "current": i + 1,
            "total": total,
            "filename": filename,
            "percent": int((i + 1) / total * 100)
        }

        if encrypt_file(file_path, password, salt):
            success_count += 1
        else:
            error_count += 1

    yield {"type": "complete", "success": success_count, "errors": error_count}


def decrypt_folder_with_progress(folder_path: str, password: str, salt: bytes):
    """
    Decrypt all encrypted files in a folder with progress updates.
    Yields progress dictionaries. Salt should be raw bytes.
    """
    if not ENCRYPTION_AVAILABLE:
        yield {"type": "error", "message": "Encryption not available"}
        return

    if not folder_path or not os.path.exists(folder_path):
        yield {"type": "complete", "success": 0, "errors": 0}
        return

    # Collect all encrypted files first
    files_to_decrypt = []
    for root, dirs, files in os.walk(folder_path):
        for file in files:
            if file.endswith(ENCRYPTED_EXTENSION):
                files_to_decrypt.append(os.path.join(root, file))

    total = len(files_to_decrypt)
    if total == 0:
        yield {"type": "complete", "success": 0, "errors": 0}
        return

    yield {"type": "start", "total": total, "action": "decrypting"}

    success_count = 0
    error_count = 0

    for i, file_path in enumerate(files_to_decrypt):
        filename = os.path.basename(file_path).replace(ENCRYPTED_EXTENSION, "")
        yield {
            "type": "progress",
            "current": i + 1,
            "total": total,
            "filename": filename,
            "percent": int((i + 1) / total * 100)
        }

        if decrypt_file(file_path, password, salt):
            success_count += 1
        else:
            error_count += 1

    yield {"type": "complete", "success": success_count, "errors": error_count}


def is_folder_encrypted(folder_path: str) -> bool:
    """Check if a folder contains encrypted files."""
    if not folder_path or not os.path.exists(folder_path):
        return False

    for root, dirs, files in os.walk(folder_path):
        for file in files:
            if file.endswith(ENCRYPTED_EXTENSION):
                return True
    return False


def get_encryption_status(folder_path: str) -> dict:
    """Get encryption status for a folder."""
    if not folder_path or not os.path.exists(folder_path):
        return {
            "exists": False,
            "encrypted_files": 0,
            "unencrypted_files": 0,
            "is_encrypted": False
        }

    encrypted_count = 0
    unencrypted_count = 0

    for root, dirs, files in os.walk(folder_path):
        for file in files:
            if file.endswith(ENCRYPTED_EXTENSION):
                encrypted_count += 1
            else:
                unencrypted_count += 1

    return {
        "exists": True,
        "encrypted_files": encrypted_count,
        "unencrypted_files": unencrypted_count,
        "is_encrypted": encrypted_count > 0 and unencrypted_count == 0
    }
