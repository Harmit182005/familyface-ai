#!/bin/bash
# Run on your Mac. Copies the code, your photos/videos and the FamilyFace library (names, tags, previews)
# to the Oracle server. Safe to run again: only new or changed files are sent.
#
#   bash deploy/upload.sh <server-ip> [path-to-ssh-key]
#   e.g.  bash deploy/upload.sh 140.238.10.20 ~/Downloads/ssh-key-2026-12-13.key
#
# Photos in Google Drive? Send only the code (the library comes back from the Drive backup):
#   CODE_ONLY=1 bash deploy/upload.sh 140.238.10.20 ~/Downloads/ssh-key-2026-12-13.key
set -euo pipefail
IP=${1:?Give the server IP address}
KEY=${2:-}
SSH="ssh -o StrictHostKeyChecking=accept-new ${KEY:+-i $KEY}"
HOST="ubuntu@$IP"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PHOTOS="${PHOTOS:-/Users/harmitsuthar/Downloads/face/JPG}"

echo "== 1/3 Code"
rsync -az --delete -e "$SSH" \
  --exclude .env --exclude .venv --exclude node_modules --exclude dist --exclude data --exclude '__pycache__' --exclude .DS_Store \
  "$ROOT/" "$HOST:familyface-ai/"

if [ -n "${CODE_ONLY:-}" ]; then
  $SSH "$HOST" "sudo mkdir -p /srv/familyface/photos /srv/familyface/data"
  echo
  echo "Code uploaded. Now on the server run:  bash ~/familyface-ai/deploy/start.sh"
  exit 0
fi

echo "== 2/3 Photos and videos from $PHOTOS (about 5 GB the first time)"
$SSH "$HOST" "sudo mkdir -p /srv/familyface/photos /srv/familyface/data && sudo chown \$USER /srv/familyface/photos"
rsync -avt --progress -e "$SSH" --exclude .DS_Store "$PHOTOS/" "$HOST:/srv/familyface/photos/"

echo "== 3/3 Library: a consistent copy of the database plus previews and face thumbnails"
if $SSH "$HOST" test -f /srv/familyface/data/familyface.db && [ -z "${FORCE_LIBRARY:-}" ]; then
  echo "The server already has a library: not overwriting it (names added online would be lost)."
  echo "New photos: open the website > Admin > Scan folder.  To replace it anyway: FORCE_LIBRARY=1 bash deploy/upload.sh ..."
  exit 0
fi
SNAP=$(mktemp -d)
sqlite3 "$ROOT/backend/data/familyface.db" ".backup '$SNAP/familyface.db'"
$SSH "$HOST" "sudo mkdir -p /srv/familyface/data && sudo chown -R \$USER /srv/familyface/data"
rsync -az --progress -e "$SSH" "$SNAP/familyface.db" "$HOST:/srv/familyface/data/"
rsync -az -e "$SSH" "$ROOT/backend/data/cache/" "$HOST:/srv/familyface/data/cache/"
rm -rf "$SNAP"

echo
echo "Uploaded. Now on the server run:  bash ~/familyface-ai/deploy/start.sh"
