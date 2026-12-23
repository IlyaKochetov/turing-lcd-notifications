# Turing LCD Notifications

A local Windows tray dashboard for a 3.5-inch Turing Smart Screen (480 × 320 landscape).

It displays your next Outlook calendar appointment, actual unread Inbox count, and active Windows notifications for any configured messenger (Telegram, MAX and eXpress are initial defaults). No messenger API keys, bots, cloud services or message-body storage are required.

![Example dashboard](demo.png)

## Install on Windows

### Source launcher (Python 3.11+)

1. Download the source ZIP, extract into a writable folder.
2. Double-click **Turing Dashboard.pyw**. If Windows has not associated the .pyw extension with Python, open it with Python's windowed launcher, or run `pyw "Turing Dashboard.pyw"`.
3. If dependencies are missing, the setup window lists the requirements, installed versions and planned changes. Click **Install and launch** to approve installation; pip output is visible in real time. If the requirements are already satisfied, the app opens directly.
4. Close the original Turing hardware-monitoring software before connecting to the LCD. Use the tray icon for Settings, live preview, source mapping, reconnect, autostart, and Exit.

A Start menu shortcut is created in the current user's profile. Closing the dashboard window hides it to the tray. Autostart is opt-in.

### Portable Windows build

A Windows build workflow creates a ZIP containing a GUI executable and its supporting libraries. Download the ZIP from [Releases](https://github.com/IlyaKochetov/turing-lcd-notifications/releases) if a build has been published, extract it, and launch **Turing Dashboard.exe**. No separate Python or pip installation is needed for the bundled build. The release workflow tests the actual packaged LCD and COM imports, including UI Automation, before publishing. You can also build locally using `build-windows.ps1`.

## Configure entirely in the app

Open **Settings** from the tray or preview window.

| Tab | Controls |
| --- | --- |
| LCD | Hardware revision, COM port, orientation, brightness, physical LCD enable, reset |
| Outlook | Calendar and Inbox, polling, subject privacy |
| Messengers | Add, edit or remove any messenger; polling, app names, AUMIDs, website hostnames, observed-source mapping |
| Tiles | Add, edit, remove or reorder tiles; select any messenger or Inbox as source; up to four enabled; custom icons, text, colors, font sizes |
| Meeting style | Calendar headings, empty state, warning thresholds, alert colors including tomorrow/later |

The editor includes a live sample preview. Appearance and source mapping changes apply without restarting. Changing LCD or Outlook worker settings requires a restart. Existing v1–v3 source mappings and tile appearance migrate automatically; MAX gets the direct folder preset if no counter mode has been chosen.

The app saves local settings to `settings.json` in its own folder. It merges missing fields from defaults, so upgrading an existing source installation preserves custom settings and the virtual environment. The public defaults do not contain machine-specific web-app AUMIDs.

## Notification details

### Direct unread counters (Windows UI Automation)

The MAX Web preset uses **unread chats in the `Новые` folder**, rather than Windows toast history. It reads the named folder's accessible badge without a browser extension, remote debugging, messenger credentials or a background service. Existing MAX settings without a counter mode migrate to this preset; select your own folder under Settings → Messengers → Edit if necessary. Keep MAX Web open and accessible. The app searches a configured Windows application ID or window-title substring, then checks the folder and badge classes. A missing window, folder, ambiguous match or unreadable badge shows an unavailable state, not zero and not stale toast history. A present folder with no badge and a recognizable folder button means zero.

The counter mode and UI Automation selectors are configurable per messenger. The optional **Unread messages in loaded chat list** mode uses class tokens for the chat-list and badge elements and can exclude muted badges. This mode counts only loaded rows, not necessarily every chat in the account. Folder counts cannot independently exclude muted chats; use a folder that matches the desired filter. The eXpress Web preset reads the `Unread` tab's own accessible name (for example `Unread 1`) on a Chrome window, matching the `tab` button class inside `tabs__list`. It ignores unread menu actions and chat contents. A recognized tab without a numeric badge is interpreted as zero; a missing or ambiguous tab is unavailable. Keep eXpress open in a dedicated Chrome window or installed web app, not an inactive browser tab. Desktop-client selectors have not been verified. Existing untouched eXpress Windows-mode settings migrate to this preset on the v3.3 upgrade; explicitly customized counter rules remain unchanged. The `diagnostics/` scripts assist with identifying accessibility elements. The Sources window shows direct counter connection status separately from Windows toast history. No message bodies or chat names are copied into logs.

### Windows notification counters

- Telegram Desktop and eXpress Desktop can use native Windows notifications. MAX can be installed from <https://web.max.ru/> as a web app. Allow notifications in each application. Enable personal chats and mentions, and mute ordinary group traffic as desired.
- Windows Notification Listener access must be granted by the user. **Sources using Windows notification mode count active Windows notifications, not the exact unread message count.** Existing active toasts count at startup and disappear when Windows removes them. Some applications leave toasts after their messages are read.
- If a site is represented only as a generic Chrome identity, it cannot be reliably mapped. Install a distinct web app and map its unique AUMID using Settings → Messengers → observed sources. Do not assign a generic browser ID to a messenger.
- The Inbox tile uses the default classic Outlook Inbox's `UnReadItemCount` property, excluding subfolders. The calendar comes from the default Outlook calendar and includes recurring appointments.
- Notification titles are off by default. When on, an application's first title field may include a sender, chat title or text preview. The dashboard does not store message bodies.

Default meeting warnings: orange at 30 minutes, red at 15 minutes, solid red panel with seconds countdown at 1 minute. Tomorrow and later meetings are grey until the meeting day. No flashing. Messenger polling is 1 second, Inbox polling is 3 seconds, calendar polling is 30 seconds.

## LCD and performance

Default: HW revision A, automatic COM detection, landscape, brightness 25%. Confirm your revision against the [hardware guide](https://github.com/mathoudebine/turing-smart-screen-python/wiki/Hardware-revisions). Revision A is the common USBMONITOR_3_5.

The LCD writer is separate from the UI and notification collector. It sends only exact changed-pixel rectangles; during slow USB writes intermediate render frames are replaced by the latest available frame. First full-screen refresh can take several seconds. The LCD must not be used by another process. Tray Exit writes a stopped screen before closing the USB connection; hiding the window keeps monitoring. Forced termination or unplugging cannot reliably update the display.

## Troubleshooting

Use the tray **Notification sources** or **Reconnect LCD**. Logs are local `dashboard.log` and `setup.log`.

With the source version after setup:

```powershell
.\.venv\Scripts\python.exe dashboard.py --identify
.\.venv\Scripts\python.exe dashboard.py --ports
.\.venv\Scripts\python.exe dashboard.py --demo
.\.venv\Scripts\python.exe -m unittest -v test_mvp
```

## Privacy and license

The app is read-only and local. No messages or email are sent, deleted or marked read. No local settings, private custom icons or logs belong in this repository.

The bundled LCD communication modules are a minimal unmodified subset of [mathoudebine/turing-smart-screen-python](https://github.com/mathoudebine/turing-smart-screen-python), commit `36ebc0a87729d7142bde2d3147e6fad5414bd75f`, distributed under GPL-3.0-or-later. The full license is in `LICENSE` and `vendor/LICENSE`. The dashboard is also GPL-3.0-or-later.
