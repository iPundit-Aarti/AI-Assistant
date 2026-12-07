# Installing Lumen on a VM (online)

This guide is for the IT administrator who installs and runs Lumen on one Linux server.
It covers a server that can reach the internet during installation. For a server without
internet access, use the offline bundle (separate guide, coming with the offline bundle).

**What you get**: one VM runs everything Lumen needs:

| Part | What it does | Where |
|---|---|---|
| Caddy | HTTPS for `https://<your name>`, forwards to Lumen | `caddy.service`, `/etc/caddy/Caddyfile` |
| lumen-api | the web app and the API on `127.0.0.1:8600` (not reachable from outside) | `lumen-api.service` |
| lumen-worker | background work: reading and indexing documents, syncs | `lumen-worker.service` |
| PostgreSQL 16 + pgvector | all of Lumen's data | `postgresql@16-main.service`, database `lumen` |

All four start on their own when the VM boots, and restart if they stop unexpectedly.

**Time**: about 30 minutes, most of it downloads (about 5 GB: Python packages and AI models).

---

## 1. Before you start

### The VM

| | `small` profile | `standard` profile |
|---|---|---|
| For | up to ~100 users, ~20,000 documents | up to ~500 users, ~100,000 documents |
| CPU | 4 vCPU | 8 vCPU |
| Memory | 16 GB | 32 GB |
| Disk (SSD, encrypted) | 100 GB | 200 GB |

- **Operating system**: Ubuntu 24.04 LTS (other versions get a warning and are not tested).
- **Access**: an account that can use `sudo`.
- **Swap**: a 4–8 GB swap file is a good safety net, especially if other software runs on
  the same VM.
- The installer warns (and carries on) if the VM is smaller than the chosen profile.

### Things to ask for

1. **A DNS name** for Lumen, for example `lumen.example.com`, pointing at the VM's address.
2. **A certificate** for that name (PEM files: the certificate with its chain, and the
   private key), from your company's certificate authority. Without one, Caddy creates its
   own small certificate authority (see [step 4](#4-first-sign-in)); browsers then warn
   until its root certificate is installed on each computer.
3. **Outgoing internet access during installation** to these addresses (HTTPS):

   | Address | For |
   |---|---|
   | `archive.ubuntu.com`, `security.ubuntu.com` | Ubuntu packages |
   | `apt.postgresql.org` | PostgreSQL 16 and pgvector |
   | `dl.cloudsmith.io` | Caddy |
   | `astral.sh`, `github.com`, `objects.githubusercontent.com` | uv, Python, the spaCy language model |
   | `pypi.org`, `files.pythonhosted.org` | Python packages |
   | `download.pytorch.org` | PyTorch (CPU build) |
   | `huggingface.co` and its download servers | the AI models Lumen runs itself |

   After installation, Lumen only needs to reach the systems you connect to it (file
   shares, Confluence, a hosted AI model, ...).
4. **Incoming access** from users' computers to the VM on ports **443** (HTTPS) and **80**
   (only forwards to HTTPS).

### The release files

You need three things from the Lumen release (your Lumen contact gives them to you, or a
developer builds them as in [Building the release files](#building-the-release-files)):

- `lumen-<version>-py3-none-any.whl`: Lumen itself, including the web app
- `lumen-<version>-requirements.txt`: the exact versions of everything Lumen needs
- the `deploy/vm` folder: `install.sh`, `lumen-upgrade`, `lumen`, two `.service` files and
  `Caddyfile.template`

Copy them to the VM, for example:

```bash
scp -r deploy/vm lumen-0.1.0-py3-none-any.whl lumen-0.1.0-requirements.txt admin@lumen-vm:~/
```

---

## 2. Install

On the VM:

```bash
cd ~/vm
sudo bash install.sh \
  --wheel ~/lumen-0.1.0-py3-none-any.whl \
  --domain lumen.example.com \
  --profile small \
  --tls-cert ~/lumen.example.com.crt --tls-key ~/lumen.example.com.key \
  --admin-email it-admin@example.com
```

| Option | Meaning |
|---|---|
| `--wheel` | the Lumen wheel; the requirements file must be in the same folder (or use `--requirements FILE`) |
| `--domain` | the DNS name people open |
| `--profile` | `small` (default) or `standard` |
| `--tls-cert`, `--tls-key` | your certificate and key; leave both out for Caddy's own certificate |
| `--bind` | listen on one IP address only (see [Sharing the VM](#sharing-the-vm-with-other-software)) |
| `--admin-email` | the first administrator; the installer asks for a password (at least 12 characters) |

To look at the web server configuration first, without changing anything:

```bash
bash install.sh --print-caddyfile --domain lumen.example.com
```

The installer prints each step. At the end it says **Lumen is installed** with the address.

### What the installer does

1. Checks the VM (Ubuntu version, CPUs, memory, disk).
2. Installs PostgreSQL 16 and pgvector from the PostgreSQL project's apt repository, Caddy
   from Caddy's apt repository, `cifs-utils` and `nfs-common` (for Windows and NFS file
   shares), and `uv` (installs Python and Lumen's packages).
3. Creates the system user `lumen` and the folders below.
4. Installs Python 3.12 and Lumen into `/opt/lumen` (owned by root; Lumen can't change its
   own code).
5. Sets PostgreSQL's `shared_buffers` for the profile (4 GB small, 8 GB standard) in
   `/etc/postgresql/16/main/conf.d/lumen.conf`.
6. Runs `lumen init`: creates the database `lumen` and four database logins
   (`lumen_migrator`, `lumen_app`, `lumen_worker`, `lumen_admin`) with random passwords,
   creates the master key that encrypts stored secrets, writes the config, creates the
   tables and downloads the AI models (about 3 GB).
7. Runs `lumen doctor` (a health check) and creates the first administrator.
8. Installs and starts `lumen-api` and `lumen-worker`, then configures Caddy.
9. Waits until Lumen answers.

### Where things are

| Path | What | Owner |
|---|---|---|
| `/etc/lumen/lumen.yaml` | settings (no passwords in it) | root, readable by `lumen` |
| `/var/lib/lumen/secrets/` | master key and database passwords (one file each, mode 600) | `lumen` |
| `/var/lib/lumen/files/` | uploaded documents and chat files | `lumen` |
| `/var/lib/lumen/models/` | AI models | `lumen` |
| `/opt/lumen/` | Python and Lumen's code | root |
| `/etc/systemd/system/lumen-*.service` | the two services | root |
| `/etc/caddy/Caddyfile`, `/etc/caddy/lumen/` | web server settings, your certificate | root, readable by `caddy` |
| `/var/backups/lumen/` | database copies made before each upgrade | root |
| `/usr/local/bin/lumen`, `/usr/local/sbin/lumen-upgrade` | admin commands | root |

> **Back up the master key now.** Copy `/var/lib/lumen/secrets/master-key` to a safe place
> (a password manager or a vault). Without it, the passwords and keys Lumen stores
> (connectors, AI model providers, email) can't be decrypted, even from a database backup.

Running `install.sh` again with the same options repairs an installation: it reinstalls
the code and the service files and keeps the config, the database and the master key.

---

## 3. Reboot test

```bash
sudo reboot
# after it is back:
systemctl status lumen-api lumen-worker caddy postgresql@16-main
```

All four show `active (running)`.

---

## 4. First sign-in

Open `https://lumen.example.com` and sign in with the administrator's email and password.

**If you used Caddy's own certificate** (no `--tls-cert`), browsers warn until they trust
Caddy's root certificate. Copy it from the VM and install it on each computer (or push it
with Group Policy / your device management):

```bash
sudo cat /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt
```

More administrators: `sudo lumen create-admin --email someone@example.com`. Company sign-in
(Microsoft Entra ID, Okta, ...) is set up in the portal under **Settings**.

---

## 5. Choose the chat model

Lumen needs an AI chat model to answer questions. In the portal open **AI models**:

- **A hosted model** (Azure OpenAI, OpenAI, Anthropic, AWS Bedrock, Google Vertex AI, ...):
  add a provider with its address and key, add a profile, click **Test**, then **Make
  default**.
- **A local model with Ollama** on the same VM, for when nothing may leave the company.
  On a VM without a GPU, answers take about 30–90 seconds; fine for trying Lumen out.

### Ollama on the same VM

Allow about 6–7 GB of memory for `qwen3:8b`, on top of Lumen's own. Bigger models (14B and
up) are too slow without a GPU.

```bash
curl -fsSL https://ollama.com/install.sh | sh
# one model in memory and one answer at a time, so memory use stays steady:
sudo systemctl edit ollama
```

In the editor, add:

```ini
[Service]
Environment="OLLAMA_MAX_LOADED_MODELS=1"
Environment="OLLAMA_NUM_PARALLEL=1"
```

Then:

```bash
sudo systemctl restart ollama
ollama pull qwen3:8b
```

Ollama listens on `127.0.0.1:11434` only (keep it that way; then nothing outside the VM
can reach it). In the portal: **AI models** → **Providers** → add a provider of kind
**Ollama** with the address `http://127.0.0.1:11434` → **Profiles** → add a profile with
the model `ollama_chat/qwen3:8b` → **Test** → **Make default**.

Reading large batches of documents and answering questions share the same CPUs: upload big
batches outside busy hours.

---

## 6. Day to day

| To | Run |
|---|---|
| See if everything runs | `systemctl status lumen-api lumen-worker caddy` |
| Follow the logs | `journalctl -u lumen-api -u lumen-worker -f` |
| Restart Lumen | `sudo systemctl restart lumen-worker lumen-api` |
| Check the set-up | `sudo lumen doctor` |
| Add an administrator | `sudo lumen create-admin --email someone@example.com` |
| Reset an administrator's password | `sudo lumen create-admin --email someone@example.com --reset` |

`sudo lumen <command>` runs Lumen's command line as the `lumen` user with the VM's
settings. Logs never contain passwords, message text or personal data.

Change settings in the portal where possible. Settings in `/etc/lumen/lumen.yaml` need a
restart of both services afterwards.

---

## 7. Upgrades

Copy the new wheel and its requirements file to the VM, then:

```bash
sudo lumen-upgrade ~/lumen-0.2.0-py3-none-any.whl
```

It:

1. saves a copy of the database in `/var/backups/lumen/` (`pg_dump`),
2. installs the new code,
3. stops Lumen, updates the database tables (migrations), starts Lumen again.

Lumen is unavailable for a minute or two. Uploaded files, settings and the master key
stay where they are. If the update of the tables fails, Lumen stays stopped and the
message says so.

**Going back to the previous version** (only if an upgrade failed):

```bash
sudo systemctl stop lumen-api lumen-worker
sudo -u postgres pg_restore --clean --if-exists --dbname lumen \
  /var/backups/lumen/lumen-<date>-before-upgrade-from-<old version>.dump
sudo lumen-upgrade --code-only ~/lumen-<old version>-py3-none-any.whl
sudo systemctl start lumen-worker lumen-api
```

The copies in `/var/backups/lumen/` are not removed automatically; delete old ones when
you no longer need them. Nightly backups come with a later release.

---

## Sharing the VM with other software

- **Port 443 already in use** (for example Tailscale or another web server on its own
  address): use `--bind <the VM's LAN address>`, so Caddy listens only on that address.
  Find the address with `ip -4 addr`.
- **An existing Caddyfile**: the installer saves it as
  `/etc/caddy/Caddyfile.before-lumen-<date>` and writes its own. If Caddy served other sites
  on this VM, copy their blocks back into `/etc/caddy/Caddyfile` and run
  `sudo systemctl reload caddy`.
- **Docker**: no conflict; Lumen doesn't use Docker.

### Another PostgreSQL on this VM

Lumen expects PostgreSQL 16 on port 5432. If another PostgreSQL version already uses that
port, Ubuntu gives PostgreSQL 16 the next free port and the installer stops with a message.
Choose one:

- Use a separate VM for Lumen (simplest), or
- move the other PostgreSQL to another port, or
- ask your Lumen contact about connecting Lumen to an existing PostgreSQL 16+ server with
  pgvector 0.8+.

---

## Security notes

- Lumen's API listens on `127.0.0.1` only; users reach it through Caddy over HTTPS.
- Passwords and the master key are in files readable only by the `lumen` user. Moving them
  into systemd's encrypted credentials, systemd sandboxing, memory limits and firewall
  guidance come with a later release.
- PostgreSQL accepts connections from this VM only (Ubuntu's default).

---

## Troubleshooting

| Problem | What to do |
|---|---|
| The installer stops with a message | Fix what it says, then run the same `install.sh` command again. |
| `lumen-api did not answer within 5 minutes` | `journalctl -u lumen-api -n 100`. The first start loads the AI models; on a slow disk this can take a few minutes. |
| The browser can't connect | `systemctl status caddy`; check the DNS name points at the VM and ports 80/443 are open. |
| Caddy didn't accept the Caddyfile | `journalctl -u caddy -n 50`; `bash install.sh --print-caddyfile ...` shows what was written. |
| Documents stay "waiting" | `systemctl status lumen-worker`, `journalctl -u lumen-worker -n 100`. |
| Anything else | `sudo lumen doctor` lists each check with a fix. |

---

## Building the release files

For the person who builds Lumen (needs the repository, `uv` and `pnpm`):

```bash
pnpm -C frontend install
pnpm -C frontend -r build
uv run --project backend python scripts/build_release.py
```

The wheel and the requirements file are in `backend/dist/`. Give them to the
administrator together with the `deploy/vm` folder.
