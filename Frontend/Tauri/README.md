# Nifty 50 Leaderboard · Tauri desktop

This folder contains the new desktop frontend implementation using:
- Tauri (native shell),
- React + TypeScript (UI),
- one unified app config file for desktop settings and cached preferences.

## Prerequisites (Windows)

1. Install Node.js 20 LTS (or newer LTS).
2. Install Rust toolchain:
   - `rustup-init.exe` from rustup.rs
   - choose default stable toolchain.
3. Install Microsoft C++ Build Tools:
   - Visual Studio Build Tools with "Desktop development with C++".
4. Ensure Microsoft WebView2 Runtime is installed (normally already present on Windows 10/11).

## Project Setup

```bash
cd Frontend/Tauri
npm ci
```

## Run in Development

```bash
npm run tauri dev
```

This launches:
- Vite dev server (`http://localhost:1420`) and
- native Tauri desktop shell.

## Build EXE / Installer

```bash
npm run tauri build
```

Build output (Windows) is generated under:
- `Frontend/Tauri/src-tauri/target/release/bundle/`

Typical artifacts:
- MSI installer (`.msi`)
- NSIS installer (`.exe`) depending on installed bundling tools.

## Unified App Config File

The Tauri app stores a single desktop config file:
- `app_config.json`
- location resolved by Tauri app data directory at runtime.

It contains:
- backend URL and username,
- polling intervals,
- UI preferences (theme/accent/layout),
- cached strategy settings and the last status snapshot.

New saves omit the GUI password, system settings and broker credential cache. Clear older local storage or desktop configuration before sharing a device. Browser mode uses local storage when the Tauri API is unavailable.

## Polling and UI Safety

The runtime loop is designed so live refresh does not block GUI rendering:
- status and positions polling run in separate scheduled loops,
- each loop has an in-flight guard (no overlapping request flood),
- repeated identical responses are ignored to reduce re-renders,
- transient backend failures apply delay backoff automatically.

You can tune poll intervals in Settings without modifying code.

