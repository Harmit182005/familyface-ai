#!/bin/bash
# Build and start (or update) FamilyFace on the server. Safe to run again after every code update.
# Run on the server:  bash ~/familyface-ai/deploy/start.sh
set -euo pipefail
cd "$(dirname "$0")/.."
[ -f .env ] || { echo "Create .env first:  cp .env.example .env  && nano .env"; exit 1; }

# the app runs as user 1000 inside the container and must be able to write its data folder
sudo chown -R 1000:1000 /srv/familyface/data

docker compose up -d --build

# first start after copying from the Mac: point the library at /photos (keeps every name and tag)
sleep 5
docker compose exec -T app python relocate_photos.py /Users/harmitsuthar/Downloads/face/JPG /photos 2>/dev/null \
  && echo "Photo paths moved to /photos" || true

source .env
echo
echo "FamilyFace is starting at https://$DOMAIN (the HTTPS certificate can take a minute the first time)."
echo "Logs:  docker compose logs -f"
