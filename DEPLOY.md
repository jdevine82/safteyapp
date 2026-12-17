# Deploy guide

Two parts:

1. **Dev server on your own network** (copy and paste, top to bottom).
2. **Production VPS** (same steps plus HTTPS, firewall and backups), at the end.

Lines starting with `#` are notes; you don't need to type them. Commands are for **Ubuntu 24.04**
(Debian 12 works the same). Replace anything in `CAPITALS`.

---

## Part 1: dev server on your network

### 1. Install what the app needs

```bash
sudo apt update
sudo apt install -y git python3-venv python3-pip postgresql
```

### 2. Make a user for the app and a folder for its files

```bash
sudo useradd --system --create-home --home-dir /opt/b2b-safety --shell /bin/bash b2b
sudo mkdir -p /var/lib/b2b-safety
sudo chown b2b:b2b /var/lib/b2b-safety
```

### 3. Let the server read the private GitHub repo (read-only deploy key)

```bash
sudo -u b2b mkdir -p -m 700 /opt/b2b-safety/.ssh
sudo -u b2b ssh-keygen -t ed25519 -N "" -f /opt/b2b-safety/.ssh/id_ed25519 -C "b2b-dev-server"
sudo cat /opt/b2b-safety/.ssh/id_ed25519.pub
```

Copy the line it prints (starts with `ssh-ed25519`). On GitHub open
**jdevine82/safteyapp → Settings → Deploy keys → Add deploy key**, paste it, give it a name
like "dev server", leave **Allow write access** unticked, and save.

### 4. Download the code

```bash
sudo -u b2b bash -c 'cd /opt/b2b-safety && ssh-keyscan github.com >> ~/.ssh/known_hosts && git clone git@github.com:jdevine82/safteyapp.git app'
```

### 5. Install the Python packages

```bash
sudo -u b2b bash -c 'cd /opt/b2b-safety/app && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt'
```

### 6. Make the database

Pick a database password using **only letters and numbers** (symbols such as `@ : / # % ?` break
the database address in step 7). Replace `CHOOSE_A_DB_PASSWORD` with it here and again in step 7.

```bash
sudo -u postgres psql -c "CREATE USER b2b WITH PASSWORD 'CHOOSE_A_DB_PASSWORD';"
sudo -u postgres psql -c "CREATE DATABASE b2b OWNER b2b ENCODING 'UTF8' LOCALE 'C.UTF-8' TEMPLATE template0;"
```

The `ENCODING 'UTF8'` part matters: on a server without a language setting Postgres otherwise
makes a `SQL_ASCII` database, and the app then fails with
`TypeError: cannot use a string pattern on a bytes-like object`. Check with
`sudo -u postgres psql -l` (the b2b row should say UTF8). To fix an empty database made the
old way, drop it and run the CREATE DATABASE line above again:
`sudo -u postgres psql -c "DROP DATABASE b2b;"`

If you get `password authentication failed for user "b2b"` later, set the password again with
`sudo -u postgres psql -c "ALTER USER b2b WITH PASSWORD 'CHOOSE_A_DB_PASSWORD';"` and make sure
step 7 uses exactly the same one.

### 7. Settings file

The settings file is **`/opt/b2b-safety/app/.env`** (the name starts with a dot, so plain `ls`
doesn't show it; use `sudo ls -la /opt/b2b-safety/app`). The commands below use the full path,
so they work from any folder.

```bash
sudo -u b2b cp /opt/b2b-safety/app/.env.example /opt/b2b-safety/app/.env
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
sudo -u b2b nano /opt/b2b-safety/app/.env
```

In the editor set:

- `DATABASE_URL=postgresql+psycopg://b2b:CHOOSE_A_DB_PASSWORD@localhost/b2b`
- `SECRET_KEY=` the long random line the `python3` command printed. Keep a copy somewhere safe.
  If it ever changes, the saved ServiceM8 and SMS keys can't be read and must be entered again.
- `BASE_URL=http://SERVER_IP:8000` (find the IP with `hostname -I`)
- `COOKIE_SECURE=false` (plain HTTP on your network)

Save with **Ctrl+O, Enter**, exit with **Ctrl+X**. Check it:

```bash
sudo grep -E '^(DATABASE_URL|BASE_URL|COOKIE_SECURE)=' /opt/b2b-safety/app/.env
```

### 8. Create the tables and the first admin

```bash
sudo -u b2b bash -c 'cd /opt/b2b-safety/app && set -a && . ./.env && set +a && .venv/bin/python -m app.cli init-db'
sudo -u b2b bash -c 'cd /opt/b2b-safety/app && set -a && . ./.env && set +a && .venv/bin/python -m app.cli create-admin YOUR_EMAIL "YOUR NAME"'
```

The second command prints a **set-password link**. Keep it for step 10.

### 9. Run it as a service

```bash
sudo cp /opt/b2b-safety/app/deploy/b2b-safety.service /etc/systemd/system/
sudo mkdir -p /etc/systemd/system/b2b-safety.service.d
printf '[Service]\nEnvironment=HOST=0.0.0.0\n' | sudo tee /etc/systemd/system/b2b-safety.service.d/dev.conf
sudo systemctl daemon-reload
sudo systemctl enable --now b2b-safety
sudo systemctl status b2b-safety --no-pager
```

It should say **active (running)**. If the server has a firewall on (`sudo ufw status`), open the port:

```bash
sudo ufw allow 8000/tcp
```

### 10. First sign-in

1. On a computer on the same network, open the set-password link from step 8.
2. Set your password, then sign in.
3. You'll be asked to scan a QR code with an authenticator app (Google Authenticator,
   Microsoft Authenticator or similar) because admins and supervisors need a second step.
4. Go to **Admin → Company and connections** and fill in the letterhead and logo,
   the **ServiceM8 API key** (then **Test connection** and **Sync jobs now**), and the
   **Mobile Message** API username, password and sender ID (then **Send me a test SMS**;
   your own mobile number must be saved on your user first).
5. Go to **Admin → Users and permissions** and add staff. Each person gets a set-password link.
   Use the **same email as in ServiceM8** so their jobs appear for them.

### 11. Updating after new code is pushed

```bash
sudo -u b2b bash -c 'cd /opt/b2b-safety/app && git pull && .venv/bin/pip install -r requirements.txt && set -a && . ./.env && set +a && .venv/bin/python -m app.cli init-db'
sudo systemctl restart b2b-safety
```

### 11a. Trying a new version before it goes to main

New phases arrive on a branch first so you can try them on the dev server. Back up the database
first (the upgrade adds tables), then switch to the branch. Replace `BRANCH` with the branch name
from the pull request (for phase 2 it is `claude/project-thread-v57abp`).

```bash
sudo -u postgres pg_dump -Fc b2b > /tmp/b2b-before-upgrade.dump
sudo -u b2b bash -c 'cd /opt/b2b-safety/app && git fetch origin BRANCH && git checkout BRANCH && git pull && .venv/bin/pip install -r requirements.txt && set -a && . ./.env && set +a && .venv/bin/python -m app.cli init-db'
sudo systemctl restart b2b-safety
```

`init-db` upgrades the tables and adds any new starter library entries; it never deletes data.
To go back to main afterwards (once the pull request is merged, main has everything):

```bash
sudo -u b2b bash -c 'cd /opt/b2b-safety/app && git checkout main && git pull'
sudo systemctl restart b2b-safety
```

If an upgrade goes wrong and you want the old database back:

```bash
sudo systemctl stop b2b-safety
sudo -u postgres dropdb b2b
sudo -u postgres createdb -O b2b -E UTF8 -l C.UTF-8 -T template0 b2b
sudo -u postgres pg_restore -d b2b /tmp/b2b-before-upgrade.dump
sudo -u b2b bash -c 'cd /opt/b2b-safety/app && git checkout main'
sudo systemctl start b2b-safety
```

### After upgrading to phase 2 (SWMS)

1. **Admin → Users and permissions**: turn on **Can approve SWMS** for the people who approve SWMS.
   Authors may approve their own SWMS (your choice); tick "Authors cannot approve their own SWMS"
   on the same page if you want a second person to check every SWMS (there is a matching SOG rule).
2. **Admin → SWMS settings**: check the risk bands and wording against your current SWMS template
   (they are placeholders), and the high-risk work categories.
3. **Me → My licences and tickets**: each person adds their licences (or an admin adds them from
   **Admin → Licence register**). SWMS sign-on warns when a required licence is missing or expired.

### After upgrading to phase 2c (SOGs and competency sign-offs)

1. **Admin → Users and permissions**: turn on **Can approve SOGs** for the people who publish SOGs.
2. **Library → SOGs**: write your SOGs (a supervisor starts a draft, an approver publishes it). In the
   draft, tick the library controls that should say "follow this SOG"; SWMS and Take 5 then link to it.
   Everyone gets a "SOG to read" item until they acknowledge it. Tick "Minor change" for typo fixes so
   nobody has to read it again.
3. **Library → Competency sign-offs**: seven starter items are loaded (five high-risk). Their questions
   are drafts: read each item, fix anything that doesn't match how you work, then tap **Approve the
   questions**. Workers can't take them until you do. The pass mark is 100%.

### After upgrading to phase 2d (forms, pre-starts, toolbox talks, permits, dashboard)

1. **Admin → Users and permissions**: turn on **Can approve forms** for the people who publish forms.
   Only admins can build or change forms.
2. **Forms → Form builder → Drafts and approvals**: eleven starter forms are waiting (toolbox talk,
   vehicle, ladder, EWP and power tool pre-starts, five permits, site inspection). Open each one,
   check the questions match how you work, and tap **Publish**. Nobody can fill one in until then.
   To change a starter form, publish it first, then use **Change questions**.
3. In each form's settings you can link it to task types (the job screen then lists it as needed),
   to equipment kinds (it shows on that equipment as a pre-start), and to a daily or weekly reminder.
4. Permits: a worker asks for the permit, a supervisor checks and issues it (a person can't issue
   their own), and it is closed when the work is finished. Open permits show on the dashboard.
5. The supervisor dashboard is under **Me → Dashboard**. Each job has a **Job pack PDF** button.

### After upgrading to phase 2 roof screens (working at heights)

1. **Library → Competency sign-offs**: a new high-risk item, **Rescue from height**, is loaded with
   draft questions. Approve the questions, then sign off at least one person per crew (quiz plus the
   practical check). Any SWMS that uses a harness needs a named rescuer with a current sign-off.
2. **Licences**: everyone who goes on a roof needs a **Working at heights certificate** on file. A
   missing certificate blocks that person's SWMS sign-on.
3. **Registers → Equipment**: add your harnesses and lanyards (kind "Harness or lanyard") and portable
   roof anchors, with their inspection dates. Out-of-date gear can't be picked in a SWMS.
4. How it works: a SWMS for a roof task type (or one that ticks "fall of more than 2 metres") gets a
   **Working at heights** section with four parts: roof details and photos, the roof plan (tap markers
   on a roof photo, a satellite screenshot or a photo of a hand-drawn plan), fall prevention and
   anchors, and the rescue plan with the roof surface check. It can't be submitted until each part is
   complete. When a harness is used, the approver must tick that they reviewed the roof plan.
5. On the job: each anchor needs a photo before roof work starts, nobody works alone in a harness, the
   rescuer must be on the crew, and guests photograph their certificate on the sign-on link for a
   supervisor to check.
6. Placeholders to confirm: anchor minimums of 12 kN (restraint) and 15 kN (fall arrest) per person,
   and existing anchors inspected within 12 months.

### 12. If something goes wrong

```bash
sudo journalctl -u b2b-safety -n 100 --no-pager
```

Copy the last 30 lines or so into the chat.

### After upgrading to phase 3 (AI suggestions and learning)

1. **Get a Claude API key.** Sign in at console.anthropic.com, add a payment method under Billing,
   then make a key under API keys. It starts with `sk-ant-`. Keep it out of `.env` and the repo.
2. **Admin → Company and connections → AI suggestions (Claude)**: paste the key, **Save key**, then
   **Test connection**. The key is stored encrypted and only its last four characters are shown again.
   The server needs outbound HTTPS to `api.anthropic.com`.
3. In the same section, check the limits: AI calls per person per day (default 20), per day for the
   whole company (100), and the monthly spend limit (US$30, a placeholder). Over a limit, or if Claude
   can't be reached, the app quietly falls back to the library. The model defaults to Claude Opus 5.5;
   Sonnet 5.5 costs about half as much.
4. **Admin → Server and usage** shows calls today, calls this month by use, failed calls and the
   estimated spend. The real bill is in the Claude Console.
5. What workers see: on the Take 5 hazards step, **Suggest from photo** reads the work-area photo
   (location data removed first) and lists hazards labelled **AI suggestion**. Nothing is pre-ticked
   there (the separate photo-first Take 5 does pre-tick, see below).
   The home-screen box gives the usual rule-based cards straight away, then extra AI considerations
   and up to two quick questions. With no signal the box becomes a task picker.
6. Learning: suggestions are ranked by how often and how recently similar jobs used them, and the
   Take 5 offers the last one for the same site or client as a starting point. Supervisors can pin
   or block items for a task under **Library → Hazard library**. **Admin → Library review queue** now
   shows evidence counts, lets you merge duplicates, lists habits that could become standard, stale
   items and items linked to incidents, and shows how often suggestions are accepted.
7. Before using it on real jobs, read Anthropic's current terms on how long API requests (including
   site photos) are kept, and confirm that suits the business.

### After upgrading to the photo-first Take 5 and ServiceM8 queues

1. Update and migrate as usual (step 11a: back up first, then `git pull`, `pip install -r requirements.txt`,
   then `python -m app.cli init-db`), and restart the service.
2. **Admin → Company and connections → ServiceM8 → Sync jobs now.** The sync now pulls every open job
   (status Work Order), the job queues, and bookings from yesterday to two weeks out. The first sync can
   take a minute or two with a lot of open jobs.
3. Under **Job queues** in the same section, check each queue is matched to the right person. Queues are
   matched by name (a queue called "Sam" or "Sam Smith" goes to Sam). Pick the right person for any that
   are wrong, or "Nobody" for shared queues. Your choice sticks through later syncs.
4. What workers see: **Jobs** opens on **My jobs** (booked for them, then their queue), with a search box
   for any open job. Opening a job that isn't theirs adds them to its crew in the app only, not in
   ServiceM8. The Take 5 job picker shows today's bookings, then **Your queue**, then **Find another job**.
5. **Admin → Library editor**: add, edit and retire tasks, hazards and controls, and choose which
   hazards go with each task (and which are required). Nothing is deleted; signed documents keep their
   wording. From this version, `init-db` no longer re-adds starter entries you've renamed or retired.
6. Lone-worker check-in: while a timer runs, a bar with the countdown and **I am OK** floats above the tabs
   on every screen (at the top during a Take 5). Tap the time to open the job. Timers can now be every
   10 minutes.
7. Home screen: **Start Take 5 from a photo**. The AI suggests the task and ticks the hazards and controls
   it sees; the worker unticks anything wrong. Needs signal; offline, use the normal Take 5.

### Limits of a plain-HTTP dev server

Browsers only allow GPS, offline mode (service worker) and push notifications on HTTPS pages
(or `localhost`). Over `http://SERVER_IP:8000` everything else works, including photos,
signatures, PDFs and ServiceM8, but phones won't record GPS or work offline. To test those on a
phone before the VPS, use Caddy with its own certificate:

```bash
sudo apt install -y caddy
printf 'https://SERVER_IP {\n\ttls internal\n\treverse_proxy 127.0.0.1:8000\n}\n' | sudo tee /etc/caddy/Caddyfile
sudo systemctl restart caddy
```

Then open `https://SERVER_IP` on the phone and accept the certificate warning, and set
`BASE_URL=https://SERVER_IP` and `COOKIE_SECURE=true` in `.env`, then
`sudo systemctl restart b2b-safety`. iPhones may still refuse offline mode with an untrusted
certificate; the real VPS with a proper certificate avoids that.

---

## Part 2: production VPS

Same as Part 1, with these differences:

1. **Point a domain at the VPS** (for example `safety.bordertoborder.com.au`), then install Caddy:
   `sudo apt install -y caddy`, copy `deploy/Caddyfile` to `/etc/caddy/Caddyfile`, put your
   domain in it, and `sudo systemctl restart caddy`. Caddy gets the HTTPS certificate itself.
2. **Skip** the `dev.conf` override in step 9, so the app only listens on `127.0.0.1` behind Caddy.
3. In `.env`: `BASE_URL=https://YOUR_DOMAIN` and `COOKIE_SECURE=true`.
4. **Firewall and SSH**:
   ```bash
   sudo ufw allow OpenSSH && sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw enable
   sudo apt install -y fail2ban unattended-upgrades
   # In /etc/ssh/sshd_config set: PasswordAuthentication no  and  PermitRootLogin no ; then: sudo systemctl restart ssh
   ```
   PostgreSQL listens on localhost only by default; leave it that way.
5. **Push notifications**: `.venv/bin/python -m app.cli vapid-keys`, paste both lines into `.env`, restart.
6. **Backups and the server page** (as root):
   ```bash
   sudo apt install -y gnupg rclone
   sudo sh -c 'openssl rand -base64 32 > /root/.b2b-backup-pass && chmod 600 /root/.b2b-backup-pass'
   # store a copy of /root/.b2b-backup-pass somewhere safe off the server: backups can't be opened without it
   sudo rclone config   # make a remote called "offsite" (for example Backblaze B2 or Google Drive)
   (sudo crontab -l 2>/dev/null; echo '10 2 * * * /opt/b2b-safety/app/deploy/backup.sh >> /var/log/b2b-backup.log 2>&1'; echo '*/5 * * * * DOMAIN=YOUR_DOMAIN /opt/b2b-safety/app/deploy/server-stats.sh') | sudo crontab -
   ```
7. **Outside uptime monitor**: add the address `https://YOUR_DOMAIN/healthz` to a free monitor
   (for example UptimeRobot) so you get a message if the server stops answering.

### Restore a backup (test this every quarter)

```bash
sudo gpg --batch --pinentry-mode loopback --passphrase-file /root/.b2b-backup-pass -d /var/backups/b2b-safety/db-STAMP.dump.gpg > /tmp/db.dump
sudo -u postgres createdb b2b_restore_test && sudo -u postgres pg_restore -d b2b_restore_test /tmp/db.dump
sudo -u postgres psql b2b_restore_test -c "select count(*) from take5s;"
sudo -u postgres dropdb b2b_restore_test && rm /tmp/db.dump
```
