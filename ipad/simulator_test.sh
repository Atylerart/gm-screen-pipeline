#!/bin/bash
# simulator_test.sh <GMScreen.app> <screenshot folder>: open a project made by the desktop code in an iPad simulator,
# add and publish a painting, and check the result with the desktop code.
set -euo pipefail
app="$1"; shots="$2"
here="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$shots"
work="$(mktemp -d)"
python3 "$here/simulator_project.py" make "$work"
udid="$(xcrun simctl list devices available -j | python3 -c '
import json, sys
found = [d for r, ds in json.load(sys.stdin)["devices"].items() if "iOS" in r for d in ds if "iPad" in d["name"]]
print(found[-1]["udid"])')"
xcrun simctl bootstatus "$udid" -b
xcrun simctl install "$udid" "$app"
run() {      # run <screenshot name> <NAME=value>...
  name="$1"; shift
  xcrun simctl terminate "$udid" com.atylerart.gmscreen 2>/dev/null || true
  env "${@/#/SIMCTL_CHILD_}" xcrun simctl launch "$udid" com.atylerart.gmscreen
  sleep 12
  xcrun simctl io "$udid" screenshot "$shots/$name.png"
}
run home GMS_NONE=1
project="$work/Demo"
run item GMS_OPEN="$project" GMS_USER=ana GMS_ITEM=Characters/Hero GMS_ADD="$work/painting.psd"
python3 "$here/simulator_project.py" check "$work"
run environment GMS_OPEN="$project" GMS_USER=ana GMS_ITEM=Environments/Harbor
run shared GMS_OPEN="$project" GMS_USER=ana GMS_ITEM=Characters/Hero GMS_SHARE="$work/Hero_Concept.psd"
run user GMS_OPEN="$project"
