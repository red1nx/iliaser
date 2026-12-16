# iliaser

A read-only command-line tool that mirrors files from your ILIAS courses to a
local folder.

- **Follows your dashboard.** The courses and groups on your ILIAS dashboard
  determine what is downloaded and how the folders are named.
- **Recursive.** All subfolders are included, as are cloud folders (Sciebo).
- **Incremental.** Only new and changed files are downloaded. Existing local
  files are never overwritten or deleted.
- **PDF by default.** Other file types, including video, are opt-in.
- **Read-only.** iliaser does not upload, join, leave or submit anything, and it
  does not open tests or exercises.
- **Self-contained.** uv, Python, Chromium and all caches stay inside the project
  directory. See [Uninstalling](#uninstalling) for one exception on macOS.

## Installation

macOS and Linux:

```bash
./run.sh setup
```

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File .\run.ps1 setup
```

Setup downloads uv, Python and Chromium into the project directory (about 1 GB).
A minimal Linux system may lack libraries that Chromium needs. In that case the
error message names them, and you have to install them yourself.

## Quick start

```bash
./run.sh login www.ilias.fh-dortmund.de
```

```bash
./run.sh sync --dry-run
```

```bash
./run.sh sync
```

Replace the address with that of your own institution. iliaser detects the path
to ILIAS and remembers it, so `./run.sh login` is enough from then on.

## Commands

On Windows, use `.\run.ps1` instead of `./run.sh`.

| Command | Description |
|---|---|
| `login [URL]` | Log in through a browser window. The URL is only required the first time. |
| `login [URL] --terminal` | Log in without a window, for example on a server. |
| `login [URL] --cookie` | Log in with a session cookie copied from another browser. |
| `check` | Check whether the saved session is still valid. |
| `courses` | List the dashboard entries with their `ref_id`. |
| `sync` | Download new and changed files. |
| `test` | Run the test suite. |

Options for `sync`:

| Option | Description |
|---|---|
| `--dry-run` | Show what would be downloaded without downloading it. |
| `--target PATH` | Use a different download directory. |
| `--course REF_ID` | Process only this dashboard entry. Can be repeated. |
| `--details` | List every unsupported object individually. |

ILIAS ends sessions after a period of inactivity. iliaser then asks you to log in
again, and the next `sync` continues where the last one stopped.

## Logging in without a window

```bash
./run.sh login --terminal
```

iliaser opens the login page in an invisible browser and asks for your input in the
terminal. On Linux without a graphical desktop, this mode is used automatically.

- **Check the server name.** Each prompt shows in square brackets which server
  receives your input, for example `[login.microsoftonline.com]`.
- **Second factor.** Authenticator app approvals and one-time codes are supported.
  Passkeys, Windows Hello, security keys and captchas require a browser window.
- **Failed attempts.** iliaser stops after three wrong passwords to avoid locking
  your account.
- **Unknown pages.** If iliaser does not recognise a page, it prints the page text
  and stops. It never accepts terms of use on your behalf.

If this does not work at your institution, use `--cookie`. You log in with any
browser, even on another device, and paste the session cookie into the terminal.
The command prints instructions.

## Folder structure

```text
downloads/<dashboard category>/<course>/<ILIAS folders>/<file>
```

- Categories follow the grouping on your dashboard. Changing that grouping also
  changes the folder names used for new files.
- Files and folders that are only linked in the text of a page are stored in a
  subfolder named `Linked`.

## Configuration

Settings are stored in `config.toml`. iliaser creates the file if it is missing and
never overwrites it.

```toml
[general]
target = "downloads"
request_delay = 1.0
file_types = ["pdf"]
exclude = [123456, "Course title"]

[course_names]
123456 = "Mathematics 1"
```

| Setting | Default | Description |
|---|---|---|
| `target` | `"downloads"` | Download directory, absolute or relative to the project directory. |
| `request_delay` | `1.0` | Minimum delay between two requests, in seconds. |
| `file_types` | `["pdf"]` | File types to download (see below). |
| `exclude` | `[]` | Courses and groups to skip, by `ref_id` or exact title. |
| `[course_names]` | empty | Custom folder names by `ref_id`. Applies to new files only. |

Values for `file_types`:

| Value | Downloads |
|---|---|
| `["pdf"]` | PDF files only |
| `["pdf", "docx", "zip"]` | the listed extensions |
| `["all"]` | everything **except video** |
| `["pdf", "video"]` | PDF and video files |
| `["all", "video"]` | everything |

At the end of each run, `sync` reports how many files were skipped because of their
type. The German setting names used by earlier versions are still accepted.

## How local files are handled

- **Changed in ILIAS:** the new version is saved next to the old one with a date in
  its name, for example `Script (2026-11-01).pdf`.
- **Name already taken:** if another file has the same name, the download is saved
  as `Script (2).pdf`.
- **Moved or deleted locally:** the file is downloaded again on the next `sync`.
- **Download history:** `state.json` records what has been downloaded. Without it,
  everything is downloaded again alongside the existing files.

## Limitations

- Web links, forums, tests, exercises, learning modules and embedded videos are not
  downloaded. `sync` lists unsupported object types at the end.
- Courses that use the tile view are not supported and are reported as
  `Unknown layout`.

| Environment | Status |
|---|---|
| ILIAS 9 (FH Dortmund) | Tested |
| ILIAS 8 and 10 | Link formats supported, not tested against a live system |
| macOS | Tested with window login. Terminal login not yet confirmed with a real account |
| Linux | Installation tested on Debian (ARM64). Login and sync not yet confirmed |
| Windows | Not tested |

## Security

- `session.json` contains your login session. Anyone who has this file can use ILIAS
  in your name until the session expires, so do not share it.
- On macOS and Linux, the file is readable only by your user account. It contains the
  ILIAS cookies only, not those of your single sign-on provider.
- Your password is never stored.
- `session.json`, `state.json` and the default download directory are excluded from
  Git. `config.toml` is not.

## Uninstalling

1. Back up `downloads/` if you want to keep the files.
2. Delete the project directory. It contains the program, Python, the browser, all
   caches and your saved session. The session on the ILIAS server expires on its own.
   Logging out in your regular browser does not end it.

On **macOS**, the login window also creates a few small files outside the project
directory. This cannot be prevented. They are shared with any other software that
uses "Chrome for Testing". If you do not use such software, you can remove them:

```bash
rm -r ~/Library/"Application Support"/Google/"Chrome for Testing"
```

```bash
rm ~/Library/Preferences/com.google.chrome.for.testing.plist
```

```bash
rm -r "$(getconf DARWIN_USER_CACHE_DIR)"com.google.chrome.for.testing*
```

It has not been verified whether Chromium leaves files outside the project directory
on Windows or Linux.
