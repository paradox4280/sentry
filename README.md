# Sentry

Sentry runs in the Windows system tray and lets you control your PC remotely, through a Telegram bot and an HTTP API.

### Features

- Lock, log off, reboot or shut down the PC, now or after a delay, cancel a scheduled shutdown, or put it to sleep
- Shut down, reboot, sleep or lock again and again, for example every night once nobody uses the PC
- Change the volume and press the media keys
- See which apps use most of the CPU, and close one
- See the screen, if you allow it on the PC first
- See uptime, CPU, memory, disks, battery and whether the PC is locked
- Telegram bot that only obeys the users you list, and asks before it shuts anything down
- Telegram messages when a new device stays signed in, a disk is almost full, the battery is low, there is a new version of Sentry or somebody unlocks the PC
- Web dashboard for your phone or PC, with live CPU and memory charts and a countdown you can cancel
- Settings page in the dashboard, with a QR code that connects your phone
- HTTP API with API-key authentication, optional HTTPS and Swagger documentation
- Each signed-in device has its own key and can be signed out from any other. Wrong keys lead to a waiting time
- Updates with one click, in the settings or the tray menu. If the new version does not start, the old one keeps running
- Tray menu to open the dashboard and the log, check for updates and, in the `.exe`, start Sentry with Windows

### Requirements

- Windows
- To run from source: Python 3.15.1+ and [uv](https://docs.astral.sh/uv/)

## Installation

Download the latest `.exe` from the [releases page](https://github.com/paradox4280/sentry/releases/latest), or run it from source:

```bash
git clone https://github.com/paradox4280/sentry.git
cd sentry
uv sync
```

## Configuration

When Sentry starts for the first time, it makes an API key and opens its settings in your browser. There you can:

- allow devices on your network to open Sentry, and change the port
- connect a phone: scan the QR code with its camera, and it is signed in. A code works once, for 5 minutes
- set up the Telegram bot, with a token from [@BotFather](https://t.me/BotFather)
- see which devices are signed in, and sign out one that you lost
- make a new API key, which signs out all other devices

To open the settings later, choose **Settings** in the tray menu. Sentry restarts itself to use what you saved. If it cannot start with that, it goes back to the old settings and tells you.

### Settings files

The settings are in a `.env` and a `config.json`, which you can also write yourself. Sentry looks for each one in the folder it is started from, then next to the `.exe`, then in `.sentry` in your user folder (`%USERPROFILE%\.sentry`). That last folder is where it makes them. Restart Sentry after you edit them. HTTPS can only be set up here.

`.env` holds the secrets:

```env
API_KEY=your-secret-api-key
BOT_TOKEN=your-telegram-bot-token
```

Use a long random `API_KEY`. You can leave `BOT_TOKEN` empty if the bot is disabled.

`config.json` holds the rest:

```json
{
    "server": {
        "host": "0.0.0.0",
        "port": 8443
    },
    "bot": {
        "disable": false,
        "allowed_users": [123456789],
        "notify_on_start": true
    }
}
```

| Setting | Meaning |
| --- | --- |
| `server.host` | `0.0.0.0` accepts connections from your network, `127.0.0.1` only from this PC |
| `server.port` | Port of the dashboard and the HTTP API, 8443 if you leave it out |
| `server.ssl_certfile`, `server.ssl_keyfile` | Full paths to a certificate and its key. Set both to use HTTPS |
| `server.screenshots` | `true` lets signed-in devices take pictures of the screen, `false` if you leave it out |
| `bot.disable` | `true` runs the HTTP API without the bot |
| `bot.allowed_users` | Telegram user IDs that may control the PC. Send the bot `/start` to see yours |
| `bot.notify_on_start` | Sends the allowed users a message when Sentry comes online |
| `bot.alerts` | What else the bot sends a message about: `schedule`, `sign_in`, `disk`, `battery`, `update` and `unlock`. All except `unlock` if you leave it out |

Without HTTPS the API key crosses the network unencrypted, so do not open the port to the internet.

## Usage

Run the `.exe`, or from source:

```bash
uv run -m app.main
```

The log is in `%USERPROFILE%\.sentry\sentry.log`. You can open it from the tray menu.

### Dashboard

Choose **Open Dashboard** in the tray menu, which also signs you in. To connect your phone, choose **Settings** in the tray menu and scan the QR code. The phone must be on the same network as the PC.

You can also open `http://<address of the PC>:<port>/` in any browser and sign in with your `API_KEY`. **Show Server Info** in the tray menu gives the address.

With **Stay signed in on this device** the browser gets a key of its own, which works until you sign it out there or in the settings of another device. Otherwise the browser forgets the key when you close the tab.

After 5 wrong keys a device has to wait a minute before it can try the API key again, and twice as long after each further wrong one, up to an hour. Devices that are signed in are not affected.

To see the screen from another device, choose **Settings** in the tray menu and allow screenshots. That only works on the PC itself, so nobody can switch them on with a phone that they found.

Sentry can put the PC to sleep but not wake it up, because it sleeps too.

The dashboard only knows about shutdowns and reboots that were scheduled and cancelled with Sentry since it was last started.

#### Schedules

Add them in the settings. Before a scheduled shutdown, reboot or sleep there is a warning of 5 minutes on the PC and in Telegram, and you can cancel it on the dashboard, in the tray menu or with `/cancel`.

- **Wait until nobody is using the PC** starts the 5 minutes only when nobody has pressed a key, moved the mouse or watched a film for as long as you choose. If somebody comes back in that time, it waits again. While it waits, you can still cancel it in the tray menu or with `/cancel`. After 6 hours it gives up until the next time.
- **Skip** leaves out the next time only.
- A time at which the PC was off or asleep is not made up. A schedule that waits goes on waiting if Sentry restarts, but not if the PC does.

#### Updates

Sentry looks for a newer version once a day. It tells you once about each one, on the PC and in Telegram, and you can switch the message in Telegram off. It only installs one when you choose to.

The settings also say whether there is a newer version. **Install** downloads it from this repository's [releases page](https://github.com/paradox4280/sentry/releases/latest), compares it with the checksum there and starts it. **Check for Updates** in the tray menu does the same.

The new version takes the place of the old `.exe` and keeps its file name, even if that has the old version in it. So shortcuts, **Start with Windows** and the firewall of Windows go on working. If the new version does not answer within 2 minutes, Sentry puts the old one back.

This only works in the `.exe`. From source, use `git pull` and `uv sync`.

### Telegram bot

| Command | Action |
| --- | --- |
| `/status` | Show the state of the PC |
| `/lock` | Lock the PC |
| `/logoff` | Log off |
| `/sleep` | Put the PC to sleep |
| `/reboot [delay]` | Reboot, for example `/reboot 10m` |
| `/shutdown [delay]` | Shut down, for example `/shutdown 2h` |
| `/cancel` | Cancel a scheduled reboot or shutdown |
| `/volume [0 to 100]` | Show or change the volume |
| `/mute` | Mute the sound, or switch it on again |
| `/play`, `/next`, `/previous` | Press a media key |

A delay is a number of seconds, or a number with `s`, `m` or `h`, up to 24 hours. Commands sent while the PC is off are ignored when it starts again.

### HTTP API

Send the key in the `X-API-Key` header. `timeout` is the delay in seconds.

```bash
curl -X POST -H "X-API-Key: your-secret-api-key" "http://localhost:8443/api/shutdown?timeout=600"
```

| Endpoint | Action |
| --- | --- |
| `GET /api/ping`, `GET /api/health` | Check that Sentry is running (no key needed) |
| `GET /api/status` | State of the PC, and any shutdown or reboot scheduled with Sentry |
| `POST /api/lock`, `POST /api/logoff` | Lock, log off |
| `POST /api/reboot`, `POST /api/shutdown` | Reboot, shut down (`timeout`, 2 by default) |
| `POST /api/cancel` | Cancel a scheduled reboot or shutdown |
| `POST /api/sleep` | Put the PC to sleep. Sentry cannot wake it up |
| `PUT /api/volume` | Change the volume: `{"percent": 30, "muted": false}` |
| `POST /api/media/{key}` | Press a media key: `play`, `next` or `previous` |
| `GET /api/apps` | The apps that use most of the CPU |
| `POST /api/apps/close` | Close an app: `{"name": "notepad++.exe"}`, or end it with `"force": true` |
| `GET /api/screenshot` | Picture of the screen, if the settings allow it |
| `GET /api/schedules`, `POST /api/schedules` | List the schedules, or add one: `{"action": "shutdown", "time": "01:00", "days": [0, 1, 2, 3, 4]}`. 0 is Monday |
| `PUT /api/schedules/{id}`, `DELETE /api/schedules/{id}` | Change or remove a schedule |
| `GET /api/update`, `POST /api/update` | Ask whether there is a newer version, or install it |
| `GET /api/settings`, `PUT /api/settings` | Show or change the settings. A change restarts Sentry |
| `POST /api/key` | Make a new API key. The old one stops working at once, and all other devices are signed out |
| `POST /api/connect` | QR code that signs in a phone |
| `POST /api/sign-in` | Get a key for this device with the code from a QR code (no key needed) |
| `POST /api/devices` | Get a key for this device |
| `DELETE /api/devices/{id}` | Sign out a device. `GET /api/settings` has the IDs |
| `POST /api/sign-out` | Sign out this device |

The full documentation is at `/docs` on the running server.

## Development

```bash
uv run pytest
uv run ruff check
uv run python scripts/build.py   # builds dist/Sentry-<version>.exe
```

### Releases

Releases are automatic, and the version number is not written anywhere in the code. Every push or merge to `main` runs the tests, picks the next version, builds the `.exe` and publishes it as a GitHub release.

The commit messages since the last release decide the version. With squash merging, that is the pull request title, or the commit message if the pull request has a single commit:

| Message | Example | Version |
| --- | --- | --- |
| `feat: ...` | `feat: add volume control` | 0.1.0 → 0.2.0 |
| `docs:`, `test:`, `ci:`, `chore:`, `style:`, `build:`, `refactor:` | `docs: fix a typo` | No release |
| `feat!: ...` or `BREAKING CHANGE:` in the text | `feat!: rename the config keys` | 1.4.2 → 2.0.0 (0.1.0 → 0.2.0 before 1.0) |
| Anything else | `fix: tray icon stays after exit` | 0.1.0 → 0.1.1 |

To choose the version step yourself, for example to go to 1.0.0, open **Actions → Release → Run workflow** and pick `major`, `minor` or `patch`. This needs at least one commit since the last release. A `docs:` or `chore:` commit will do, since it does not make a release by itself.
