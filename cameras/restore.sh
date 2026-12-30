#!/usr/bin/env bash
# One branch carries the public camera channel. No moving school "latest" release.
set -euo pipefail
git init -q -b redlight-v1 build/feed
git -C build/feed remote add origin https://github.com/1tsbryann/gmo-school-zones.git
prior=$(git -C build/feed ls-remote --heads origin refs/heads/redlight-v1)
if test -n "$prior"; then
  git -C build/feed fetch --depth=1 origin refs/heads/redlight-v1
  git -C build/feed reset --hard FETCH_HEAD
  python3.12 cameras/channel.py build/feed
  cp -r build/feed build/previous
fi
