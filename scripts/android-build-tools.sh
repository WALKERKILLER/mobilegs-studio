#!/usr/bin/env bash
set -euo pipefail

tools="$ANDROID_HOME/build-tools/36.0.0"
if [[ ! -x "$tools/apksigner" || ! -x "$tools/aapt2" ]]; then
  "$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" --install 'build-tools;36.0.0'
fi
"$tools/apksigner" version
"$tools/aapt2" version
