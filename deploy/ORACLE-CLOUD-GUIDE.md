# Put FamilyFace online 24/7 for free (Oracle Cloud "Always Free")

You get a free server that runs all the time, even when your Mac is off:
4 CPU cores, 24 GB RAM and up to 200 GB of disk, which is plenty for your 5 GB of photos and videos.
Your names, tags and corrections come along, so nothing has to be redone.

Time needed: about 1 hour (most of it is the 5 GB upload).

---

## Step 1 — Create the Oracle Cloud account (you do this)
1. Go to **https://signup.cloud.oracle.com** and sign up.
2. **Home region:** pick the one closest to your family (for India: *India West (Mumbai)* or *India South (Hyderabad)*).
   It can't be changed later.
3. Oracle asks for a credit/debit card **only to check you are a real person**. The Always Free
   resources used in this guide are never charged. (You may see a small temporary hold that is returned.)

## Step 2 — Create the server
1. Menu ☰ → **Compute → Instances → Create instance**.
2. **Name:** `familyface`.
3. **Image:** click *Change image* → **Ubuntu** → *Canonical Ubuntu 24.04*.
4. **Shape:** click *Change shape* → **Ampere** → `VM.Standard.A1.Flex` → set **4 OCPUs** and **24 GB memory**.
   It must say **"Always Free-eligible"**.
5. **SSH keys:** choose *Generate a key pair for me* → **Save private key** (a `.key` file goes to Downloads).
   Keep this file safe: it is the only way into the server.
6. **Boot volume:** tick *Specify a custom boot volume size* → **100 GB**.
7. Click **Create**. After 1–2 minutes it says *Running*. Copy the **Public IP address** (e.g. `140.238.10.20`).

> **"Out of capacity for shape VM.Standard.A1.Flex"?** This is common. Try another *Availability domain*
> in the same form, or simply try again a few hours later. It always works eventually.

## Step 3 — Open the web ports
1. On the instance page click the **Subnet** link → **Security Lists** → *Default Security List*.
2. **Add Ingress Rules**, twice:
   - Source CIDR `0.0.0.0/0`, IP Protocol TCP, Destination port **80**
   - Source CIDR `0.0.0.0/0`, IP Protocol TCP, Destination port **443**

## Step 4 — Get a free web address
1. Go to **https://www.duckdns.org** and sign in (Google is fine).
2. Type a name, e.g. `havanphotos` → **add domain**.
3. Put the server's **Public IP** in the *current ip* box → **update ip**.

Your site will be **https://havanphotos.duckdns.org** (with your own name).
*(No-signup alternative: `140-238-10-20.sslip.io`, which is your IP with dashes.)*

## Step 5 — Upload everything from your Mac
Open **Terminal** on your Mac and run these (use your own key file name and IP):

```bash
chmod 600 ~/Downloads/ssh-key-*.key
```

```bash
ssh -i ~/Downloads/ssh-key-*.key ubuntu@140.238.10.20 "sudo apt-get update -y && sudo apt-get install -y rsync"
```
(Type `yes` if it asks whether to trust the server.)

```bash
cd ~/Downloads/face/familyface-ai && bash deploy/upload.sh 140.238.10.20 ~/Downloads/ssh-key-*.key
```
This sends the code, all photos and videos, and your library (names, tags, previews).
It takes a while the first time (about 5.5 GB). If it stops, run it again: it continues where it left off.

## Step 6 — Start the website on the server
Log in to the server:
```bash
ssh -i ~/Downloads/ssh-key-*.key ubuntu@140.238.10.20
```
Then, **on the server**:
```bash
bash ~/familyface-ai/deploy/server-setup.sh
```
```bash
exit
```
Log in again (same `ssh` command as above), then:
```bash
cd ~/familyface-ai && cp .env.example .env && nano .env
```
Change both lines to your address, e.g. `DOMAIN=havanphotos.duckdns.org` and
`FAMILYFACE_PUBLIC_URL=https://havanphotos.duckdns.org`. Save with **Ctrl+O, Enter, Ctrl+X**.

```bash
bash deploy/start.sh
```
The first build takes 5–10 minutes.

## Step 7 — Set the passwords (important: do this before sharing the link)
Still on the server, in `~/familyface-ai`:

**New admin password.** The old one was written in a chat, so choose a new one:
```bash
docker compose exec app python set_admin.py
```
**Family password.** Relatives need this to see and download photos. They can't change anything:
```bash
docker compose exec app python set_admin.py --family
```

Open **https://your-name.duckdns.org**. You'll see the family password page, and you're live. 🎉
Share the link and the family password with relatives (for example in your family WhatsApp group).

---

## Later

**Adding new photos.** Put them in `~/Downloads/face/JPG` on your Mac and run Step 5's `upload.sh` command again.
Only new files are sent, and your online tags are never overwritten. Then on the website: **Admin → Scan folder**.

**Updating the app** after code changes: run `upload.sh` again, then on the server `bash ~/familyface-ai/deploy/start.sh`.

**Backup of names and tags** (run on your Mac, every few weeks):
```bash
ssh -i ~/Downloads/ssh-key-*.key ubuntu@140.238.10.20 "sqlite3 /srv/familyface/data/familyface.db '.backup /tmp/ff.db'" && scp -i ~/Downloads/ssh-key-*.key ubuntu@140.238.10.20:/tmp/ff.db ~/Downloads/familyface-backup.db
```

**Change the family password** (everyone must enter the new one):
`docker compose exec app python set_admin.py --family`

**Something wrong?** On the server: `cd ~/familyface-ai && docker compose logs --tail 100`

**Keeping the free server.** Oracle can reclaim Always Free servers that sit almost completely idle for 7 days.
If you get a warning email, upgrade the account to *Pay As You Go* (Billing → Upgrade). The Always Free
server stays free, and idle servers are no longer reclaimed. Setting a budget alert of ₹1 in *Billing → Budgets* tells you if anything ever costs money.
