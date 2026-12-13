#!/bin/bash
# One-time setup of a fresh Oracle Cloud Ubuntu server (22.04 / 24.04, ARM or x86).
# Run on the server:  bash ~/familyface-ai/deploy/server-setup.sh
set -euo pipefail

echo "== Installing Docker"
sudo apt-get update -y
sudo apt-get install -y docker.io docker-compose-v2 sqlite3 rsync
sudo usermod -aG docker "$USER"

echo "== Opening ports 80 and 443 in the server firewall (Oracle images block them by default)"
for port in 80 443; do
  sudo iptables -C INPUT -p tcp --dport $port -m state --state NEW -j ACCEPT 2>/dev/null \
    || sudo iptables -I INPUT 6 -p tcp --dport $port -m state --state NEW -j ACCEPT
done
sudo apt-get install -y iptables-persistent >/dev/null 2>&1 || true
sudo netfilter-persistent save || true

echo "== Creating /srv/familyface/{photos,data}"
sudo mkdir -p /srv/familyface/photos /srv/familyface/data
sudo chown -R "$USER":"$USER" /srv/familyface

echo
echo "Done. Log out and back in once (so Docker works without sudo), then upload the photos from your Mac."
