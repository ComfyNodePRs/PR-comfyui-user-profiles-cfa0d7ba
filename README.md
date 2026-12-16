# ComfyUI User Profiles

Private profiles for a ComfyUI installation that more than one person, or more than one project, uses. Each profile has its own input and output folders. Add a password, and the files in those folders are encrypted whenever the profile is locked.

![Lock screen](screenshots/lock-screen.jpg)

## Features

- **Separate folders:** input, output and previews follow the open profile.
- **Encryption at rest:** AES-256-GCM, applied to everything in the profile's folders when it is locked.
- **Lock screen:** while a protected profile is open, browsers and API clients that have not unlocked it are refused.
- **Automatic locking:** after a period of inactivity, and when ComfyUI closes.
- **Crash recovery:** if ComfyUI crashes or its window is closed, a small background process encrypts the files seconds later. After a power cut, it happens on the next start. No password needed.
- **Switch without reloading:** change profiles from the toolbar and keep working.

This is not a multi-user server. One profile is open at a time for the whole ComfyUI instance. For simultaneous users with roles and permissions, see [ComfyUI-Usgromana](https://github.com/DayMan84/ComfyUI-Usgromana).

## Installation

Clone into `custom_nodes`, install the requirement and restart ComfyUI:

```bash
cd ComfyUI/custom_nodes
git clone https://github.com/femanzo/comfyui-user-profiles.git
pip install -r comfyui-user-profiles/requirements.txt
```

With the Windows portable version, run `python_embeded\python.exe -m pip install -r ...` instead of `pip`.

Requires Python 3.10 or later. Tested with ComfyUI 0.49.1 on Windows; the test suite also runs on Linux. The toolbar button needs a frontend that supports action bar buttons. Without it, use **Extensions > Open profiles** in the menu.

## Usage

1. Click the profile button in the toolbar, then **New profile**.
2. Enter a name and, for encryption, a password with at least 8 characters.
3. Leave the folders empty to get private ones, or choose your own. Files already in a folder you choose are encrypted right away.
4. Click **Open** to switch to the profile, and **Lock** when you are done.

![Profiles window](screenshots/profiles.jpg)

When profiles exist, ComfyUI starts at the lock screen. **Continue without a profile** opens ComfyUI with the default folders, and locked profiles stay encrypted.

> **There is no password recovery.** Without the password, encrypted files are lost. Keep a backup of anything you cannot recreate.

### Choosing folders

Profiles without a password can use subfolders of ComfyUI's `input` and `output` folders. Profiles with one cannot, because ComfyUI serves those folders to every client. To use any other location, add it to `user/user_profiles/settings.json` and restart ComfyUI:

```json
{
  "allowed_roots": ["D:\\Private"],
  "allow_remote_management": false,
  "watchdog": true
}
```

This can only be changed in the file, so nobody can use the API to read or encrypt other folders on your computer.

### Using ComfyUI from another device

Other devices can unlock and lock profiles, but only the computer that runs ComfyUI can create, edit or delete them. Set `allow_remote_management` to `true` to change that, for example in Docker.

Behind a reverse proxy, make it send `X-Forwarded-For` (in nginx, `proxy_set_header X-Forwarded-For $remote_addr;`). Without that header, remote visitors look like local ones and could manage profiles.

Use HTTPS on any network you do not trust, because the password is sent to the server.

### The watchdog

Opening an encrypted profile starts a second Python process, [`profiles/watchdog_process.py`](profiles/watchdog_process.py), which waits for ComfyUI to end. If files were left open, it encrypts them and exits. It only has the public key, so it can lock files but not open them, and it writes what it did to `user/user_profiles/watchdog.log`.

Set `watchdog` to `false` to do without it. Files left open by a crash are then encrypted on the next start. It cannot help when the whole computer stops, or when a program ends ComfyUI together with all its child processes.

### Scripts and API clients

While a protected profile is open, API requests without its session return `401`. Lock the profile or open one without a password before running scripts.

## Security

| | |
|---|---|
| Password | scrypt (N=2^17, r=8, p=1) wraps the profile's private key. The password and its hash are never stored. |
| Files | X25519 key agreement with a new key for each file, then AES-256-GCM in 1 MiB chunks. Changes and truncation are detected. |
| Sessions | Random tokens in `HttpOnly` cookies, valid until the profile is locked. |
| Guessing | After 5 wrong passwords, waits grow from 30 seconds to 15 minutes. |

Each file is fully written before its original is removed, so an interruption leaves at least one complete copy.

### What it does not protect

- **Files while the profile is open.** They are normal files that other programs and custom nodes can read.
- **File names, sizes and dates**, which stay visible.
- **Saved workflows, browser drafts and logs.** These belong to ComfyUI, not to the profile.
- **Deleted data.** Originals are deleted, not wiped, and could be recovered from the disk. Use full-disk encryption against that.
- **Profiles with a password but no encryption.** The password only protects access through ComfyUI.

### What it changes in ComfyUI

- Adds a middleware that answers `401` to clients without a session while a protected profile is open.
- Changes ComfyUI's input, output and temp folders when you switch profiles.
- Clears the run history and the node cache on each switch, so cached nodes do not write to the previous profile.
- Removes a protected profile's files from ComfyUI's asset index when it is locked, because the index keeps names, metadata and previews.
- Encrypts the open profile when ComfyUI closes.

It makes no network requests. The only program it runs is its own [watchdog](#the-watchdog).

## Upgrading from version 1

Profiles are imported automatically, and folders you already used stay allowed. Open each protected profile once with its current password to convert its files to the new format.

Folders inside ComfyUI's `input` or `output` keep working, but move them elsewhere. While the profile is locked, ComfyUI still lets any client read files there that are not encrypted, and overwrite the encrypted ones.

Version 1 did not re-encrypt files when a password changed. If some of them cannot be opened, choose **Try an older password** and enter the one used when they were encrypted.

Do not go back to version 1 after upgrading: it cannot read the new files.

## Development

```bash
pip install -r requirements.txt pytest aiohttp
pytest
```

Commits follow [Conventional Commits](https://www.conventionalcommits.org/). Releases are created by release-please.

## License

[MIT](LICENSE)
