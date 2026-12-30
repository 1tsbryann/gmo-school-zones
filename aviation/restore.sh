#!/usr/bin/env bash
# Disposable hosted checkout. A failed listing must abort rather than bootstrap again.
set -euo pipefail
git init -q -b aviation-v1 build/feed
git -C build/feed remote add origin https://github.com/1tsbryann/gmo-school-zones.git
prior=$(git -C build/feed ls-remote --heads origin refs/heads/aviation-v1)
if test -n "$prior"; then
  git -C build/feed fetch --depth=1 origin refs/heads/aviation-v1
  git -C build/feed reset --hard FETCH_HEAD
  python3.12 aviation/channel.py build/feed --restore
  mkdir build/previous
  cp build/feed/aircraft.gma build/previous/
fi
