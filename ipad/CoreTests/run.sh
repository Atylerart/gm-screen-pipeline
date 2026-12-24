#!/bin/sh
# Check the iPad app's file rules against the desktop code: both make the same project, and every file must be
# byte for byte the same. Needs Swift and Python 3.
set -e
cd "$(dirname "$0")"
rm -rf Sources/GMSCore && mkdir -p Sources && cp -R ../GMScreen/Core Sources/GMSCore
GMS_GOLDEN="$(mktemp -d)"
export GMS_GOLDEN
python3 golden.py make "$GMS_GOLDEN"
swift test
python3 golden.py check "$GMS_GOLDEN"
