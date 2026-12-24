# GM's Screen for iPad

Concept art for a GM's Screen project, with the same folders, names, tasks and statuses as the desktop app. It is a
separate app: nothing in `src/` depends on it.

- **Projects** are folders picked in Files: on the iPad, in iCloud Drive, or on a network share. New projects can be
  made here and opened on desktop.
- **Concept**: an item's paintings are `<Name>_Concept.psd`, `<Name>_Concept_02.psd`, ... beside its Blender files, as on
  desktop. Open in Procreate or Photoshop sends a copy through the share sheet. Share it back to GM's Screen as PSD to
  save a new version; the version it replaces moves to `.local/Kept_<time>/`.
- **Publish** writes a painting's flattened image to `Ref/<painting>.png` and records it for the desktop app.
- Images shared to the app go in `Ref/`.

## Install (Xcode on a Mac, free Apple ID)
1. Install Xcode 27 or later from the Mac App Store (iPadOS 27 needs it). It needs macOS 26.6 or later.
2. Download this repository (Code > Download ZIP) and open `ipad/GMScreen.xcodeproj`.
3. Xcode > Settings > Accounts: add your Apple ID.
4. Pick the GMScreen project, then the GMScreen target > Signing & Capabilities > Team: your name (Personal Team).
5. Connect the iPad with a cable and tap Trust. On the iPad, turn on Settings > Privacy & Security > Developer Mode
   (it restarts).
6. Pick the iPad at the top of the Xcode window and press Run. If the iPad says the developer isn't trusted, allow it
   in Settings > General > VPN & Device Management.

With a free Apple ID the app stops opening after 7 days. Press Run again to renew it; projects are kept.

## Code
- `GMScreen/Core`: file rules, a Swift copy of what the app needs from `src/gms_core`. `CoreTests/run.sh` makes the same
  project with both and compares every file, so a change to one without the other fails in CI.
- `GMScreen/UI`: the SwiftUI app. Files in `GMScreen/` are part of the app without being listed in the Xcode project.
- `simulator_test.sh`: runs the app in a simulator on a project made by the desktop code (CI: `.github/workflows/ipad.yml`).
