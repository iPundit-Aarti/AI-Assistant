#!/usr/bin/env bash
# Lumen installer for one Ubuntu 24.04 VM (task 2.9; DESIGN §21.2 steps 1-6, §21.4).
#
#   sudo bash install.sh --wheel lumen-0.1.0-py3-none-any.whl --domain lumen.example.com
#
# Read docs/install/vm.md first. One VM runs Caddy (HTTPS), lumen-api, lumen-worker and
# PostgreSQL 16 with pgvector. Running it again repairs an install and keeps the config,
# database and master key; upgrades use `sudo lumen-upgrade <new wheel>`.
# Hardening (systemd sandboxing, secrets as systemd credentials) and backups come in phase 11.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PG_MAJOR=16
UV_VERSION=0.13.10
DATA=/var/lib/lumen
ETC=/etc/lumen
CONFIG=$ETC/lumen.yaml
VENV=/opt/lumen/venv
CADDY_TLS_DIR=/etc/caddy/lumen
CADDYFILE=/etc/caddy/Caddyfile
CADDY_MARKER="Managed by Lumen"
# Keeps the keyring library away from desktop key stores a server doesn't have:
# Lumen then keeps its master key and database passwords in $DATA/secrets (mode 600).
NO_KEYRING=keyring.backends.fail.Keyring

WHEEL=""
REQUIREMENTS=""
DOMAIN=""
PROFILE=small
BIND=""
PATH_PREFIX=""
TLS_CERT=""
TLS_KEY=""
ADMIN_EMAIL=""
PRINT_CADDYFILE=0

usage() {
  cat <<'EOF'
Usage: sudo bash install.sh --wheel FILE --domain NAME [options]

Required:
  --wheel FILE          the Lumen wheel (lumen-<version>-py3-none-any.whl); its
                        lumen-<version>-requirements.txt must be in the same folder
  --domain NAME         the name people open in the browser, e.g. lumen.example.com

Options:
  --profile NAME        size profile: small (4 vCPU, 16 GB) or standard (8 vCPU, 32 GB);
                        default small
  --bind ADDRESS        listen for HTTPS on this IP address only (default: all addresses)
  --path-prefix PATH    Lumen is published under this path of another site, e.g. /chatbot
                        behind the company portal's reverse proxy: Caddy then also accepts
                        addresses starting with PATH (and removes it); set server.public_url
                        to the address people open, e.g. https://portal.example.com/chatbot
  --tls-cert FILE       the site's certificate (PEM, full chain) ...
  --tls-key FILE        ... and its private key (PEM); without them Caddy makes its own
                        internal certificate authority ("tls internal")
  --admin-email EMAIL   the first administrator (asked for when missing)
  --requirements FILE   the requirements file, if it is not next to the wheel
  --print-caddyfile     only print the Caddyfile these options produce, change nothing
  -h, --help            this help

Details: docs/install/vm.md
EOF
}

die_usage() {
  echo "install.sh: $1" >&2
  echo "Run 'bash install.sh --help' for the options." >&2
  exit 2
}

fail() {
  echo "install.sh: $1" >&2
  exit 1
}

step() {
  echo
  echo "==> $1"
}

needs_value() {
  if [[ -z "${2:-}" || "${2:0:2}" == "--" ]]; then
    die_usage "$1 needs a value"
  fi
}

parse_options() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --wheel) needs_value "$1" "${2:-}"; WHEEL=$2; shift 2 ;;
      --requirements) needs_value "$1" "${2:-}"; REQUIREMENTS=$2; shift 2 ;;
      --domain) needs_value "$1" "${2:-}"; DOMAIN=$2; shift 2 ;;
      --profile) needs_value "$1" "${2:-}"; PROFILE=$2; shift 2 ;;
      --bind) needs_value "$1" "${2:-}"; BIND=$2; shift 2 ;;
      --path-prefix) needs_value "$1" "${2:-}"; PATH_PREFIX=${2%/}; shift 2 ;;
      --tls-cert) needs_value "$1" "${2:-}"; TLS_CERT=$2; shift 2 ;;
      --tls-key) needs_value "$1" "${2:-}"; TLS_KEY=$2; shift 2 ;;
      --admin-email) needs_value "$1" "${2:-}"; ADMIN_EMAIL=$2; shift 2 ;;
      --print-caddyfile) PRINT_CADDYFILE=1; shift ;;
      -h | --help) usage; exit 0 ;;
      *) die_usage "unknown option: $1" ;;
    esac
  done
  if [[ $PRINT_CADDYFILE -eq 0 && -z $WHEEL ]]; then
    die_usage "--wheel is required"
  fi
  if [[ -z $DOMAIN ]]; then
    die_usage "--domain is required"
  fi
  if [[ ! $DOMAIN =~ ^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$ ]]; then
    die_usage "--domain must be a host name like lumen.example.com"
  fi
  if [[ $PROFILE != small && $PROFILE != standard ]]; then
    die_usage "--profile must be small or standard"
  fi
  if [[ -n $BIND && ! $BIND =~ ^[0-9A-Fa-f:.]+$ ]]; then
    die_usage "--bind must be an IP address"
  fi
  if [[ -n $PATH_PREFIX && ! $PATH_PREFIX =~ ^(/[A-Za-z0-9._-]+)+$ ]]; then
    die_usage "--path-prefix must be a path like /chatbot"
  fi
  if [[ -n $TLS_CERT && -z $TLS_KEY ]]; then
    die_usage "--tls-cert needs --tls-key"
  fi
  if [[ -z $TLS_CERT && -n $TLS_KEY ]]; then
    die_usage "--tls-key needs --tls-cert"
  fi
  if [[ $ADMIN_EMAIL =~ [[:space:]] ]]; then
    die_usage "--admin-email must not contain spaces"
  fi
}

# The Caddyfile for these options (DESIGN §21.2 step 6).
render_caddyfile() {
  local tls="tls internal" line
  if [[ -n $TLS_CERT ]]; then
    tls="tls $CADDY_TLS_DIR/cert.pem $CADDY_TLS_DIR/key.pem"
  fi
  while IFS= read -r line; do
    case "$line" in
      *'{{BIND}}'*)
        if [[ -n $BIND ]]; then
          printf '%s\n' "${line/'{{BIND}}'/bind $BIND}"
        fi
        ;;
      *'{{PATH_PREFIX}}'*)
        if [[ -n $PATH_PREFIX ]]; then
          printf '%s\n' "${line/'{{PATH_PREFIX}}'/uri strip_prefix $PATH_PREFIX}"
        fi
        ;;
      *)
        line="${line//'{{DOMAIN}}'/$DOMAIN}"
        printf '%s\n' "${line//'{{TLS}}'/$tls}"
        ;;
    esac
  done <"$HERE/Caddyfile.template"
}

as_lumen() {
  # Runs the `lumen` command as the lumen user with the VM config.
  /usr/local/bin/lumen "$@"
}

check_system() {
  step "Checking this machine"
  [[ $EUID -eq 0 ]] || fail "run it as root: sudo bash install.sh ..."
  [[ -f $WHEEL ]] || fail "wheel not found: $WHEEL"
  [[ $(basename "$WHEEL") == lumen-*-py3-none-any.whl ]] ||
    fail "$WHEEL is not a Lumen wheel (lumen-<version>-py3-none-any.whl)"
  if [[ -z $REQUIREMENTS ]]; then
    REQUIREMENTS="${WHEEL%-py3-none-any.whl}-requirements.txt"
  fi
  [[ -f $REQUIREMENTS ]] ||
    fail "requirements file not found: $REQUIREMENTS (scripts/build_release.py makes it)"
  if [[ -n $TLS_CERT ]]; then
    [[ -f $TLS_CERT ]] || fail "certificate not found: $TLS_CERT"
    [[ -f $TLS_KEY ]] || fail "private key not found: $TLS_KEY"
  fi

  # shellcheck disable=SC1091
  . /etc/os-release
  if [[ ${ID:-} != ubuntu || ${VERSION_ID:-} != 24.04 ]]; then
    echo "WARNING: this installer is made for Ubuntu 24.04; this is ${PRETTY_NAME:-unknown}."
  fi
  local cpus memory_gb free_gb want_cpus=4 want_gb=15
  if [[ $PROFILE == standard ]]; then
    want_cpus=8
    want_gb=31
  fi
  cpus=$(nproc)
  memory_gb=$(awk '/^MemTotal:/ {printf "%d", $2 / 1024 / 1024}' /proc/meminfo)
  free_gb=$(df --output=avail -BG /var/lib | tail -n 1 | tr -dc '0-9')
  echo "CPUs: $cpus, memory: ${memory_gb} GB, free disk in /var/lib: ${free_gb} GB."
  if ((cpus < want_cpus || memory_gb < want_gb)); then
    echo "WARNING: the $PROFILE profile expects at least $want_cpus CPUs and $((want_gb + 1)) GB."
  fi
  if ((free_gb < 20)); then
    echo "WARNING: less than 20 GB free in /var/lib (models alone take about 3 GB)."
  fi
}

install_packages() {
  step "Installing PostgreSQL $PG_MAJOR with pgvector, Caddy, file-share tools and uv"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y ca-certificates curl gnupg postgresql-common cifs-utils nfs-common \
    debian-keyring debian-archive-keyring apt-transport-https
  # The PostgreSQL project's apt repository (apt.postgresql.org).
  if [[ ! -e /etc/apt/sources.list.d/pgdg.list && ! -e /etc/apt/sources.list.d/pgdg.sources ]]; then
    /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
  fi
  # Caddy's apt repository.
  if [[ ! -e /usr/share/keyrings/caddy-stable-archive-keyring.gpg ]]; then
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key |
      gpg --batch --yes --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt \
      >/etc/apt/sources.list.d/caddy-stable.list
    chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg \
      /etc/apt/sources.list.d/caddy-stable.list
  fi
  apt-get update
  apt-get install -y "postgresql-$PG_MAJOR" "postgresql-$PG_MAJOR-pgvector" caddy
  if ! /usr/local/bin/uv --version 2>/dev/null | grep -q "^uv $UV_VERSION"; then
    curl -LsSf "https://astral.sh/uv/$UV_VERSION/install.sh" |
      env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
  fi
}

create_user_and_folders() {
  step "Creating the lumen user and folders"
  if ! id -u lumen >/dev/null 2>&1; then
    useradd --system --user-group --home-dir "$DATA" --shell /usr/sbin/nologin lumen
  fi
  install -d -m 0755 /opt/lumen
  install -d -m 0750 -o lumen -g lumen "$DATA" "$DATA/files"
  install -d -m 0750 -o root -g lumen "$ETC"
}

install_code() {
  step "Installing Lumen into $VENV"
  install -m 0755 "$HERE/lumen-upgrade" /usr/local/sbin/lumen-upgrade
  install -m 0755 "$HERE/lumen" /usr/local/bin/lumen
  /usr/local/sbin/lumen-upgrade --code-only --requirements "$REQUIREMENTS" "$WHEEL"
}

configure_postgres() {
  step "Configuring PostgreSQL $PG_MAJOR for the $PROFILE profile"
  local port shared_buffers=4GB conf="/etc/postgresql/$PG_MAJOR/main/conf.d/lumen.conf" wanted
  port=$(pg_conftool "$PG_MAJOR" main show port | awk '{print $NF}')
  if [[ $port != 5432 ]]; then
    fail "PostgreSQL $PG_MAJOR listens on port $port, because another PostgreSQL uses 5432. \
See 'Another PostgreSQL on this VM' in docs/install/vm.md."
  fi
  if [[ $PROFILE == standard ]]; then
    shared_buffers=8GB
  fi
  wanted="# Written by Lumen's install.sh (profile $PROFILE, DESIGN §21.4).
shared_buffers = $shared_buffers"
  if [[ ! -f $conf || $(cat "$conf") != "$wanted" ]]; then
    printf '%s\n' "$wanted" >"$conf"
    systemctl restart "postgresql@$PG_MAJOR-main"
    echo "shared_buffers = $shared_buffers (PostgreSQL restarted)."
  fi
}

init_lumen() {
  step "Setting up Lumen: config, master key, database, models"
  if [[ -f $CONFIG ]]; then
    echo "$CONFIG exists: keeping the config, the database and the master key."
    as_lumen migrate
    return
  fi
  # `lumen init --admin-url` creates the database and the four roles through the postgres
  # superuser. On Ubuntu that login works only for the OS user postgres (peer
  # authentication over the local socket), so init runs as postgres this once, inside
  # Lumen's data folder; afterwards everything there belongs to lumen. The roles connect
  # over TCP to localhost with their own passwords, kept in $DATA/secrets.
  # `--config` with an empty file: postgres may not look inside $ETC (root:lumen 0750),
  # where `lumen` would otherwise search for a config before running init.
  local start_config="$DATA/.init-start.yaml"
  chown postgres:lumen "$DATA"
  install -d -m 0750 -o postgres -g lumen "$DATA/models" "$DATA/models/hf-home"
  install -m 0640 -o postgres -g lumen /dev/null "$start_config"
  (
    cd "$DATA"
    runuser -u postgres -- env HOME="$DATA" HF_HOME="$DATA/models/hf-home" \
      PYTHON_KEYRING_BACKEND="$NO_KEYRING" \
      "$VENV/bin/lumen" --config "$start_config" init --home "$DATA" --profile "$PROFILE" \
      --admin-url "postgresql://postgres@/postgres?host=/var/run/postgresql"
  ) || {
    rm -f "$start_config"
    chown -R lumen:lumen "$DATA"
    fail "lumen init failed (message above). Fix it, then run install.sh again."
  }
  rm -f "$start_config"
  chown -R lumen:lumen "$DATA"
  install -m 0640 -o root -g lumen "$DATA/lumen.yaml" "$CONFIG"
  rm "$DATA/lumen.yaml"
  cat >>"$CONFIG" <<EOF
# Added by install.sh: Caddy serves https://$DOMAIN and forwards to this address.
server:
  host: 127.0.0.1
  port: 8600
  public_url: https://$DOMAIN$PATH_PREFIX
EOF
  echo "Config: $CONFIG"
}

check_setup() {
  step "Checking the set-up (lumen doctor)"
  as_lumen doctor || echo "WARNING: lumen doctor found problems (see above)."
}

create_first_admin() {
  if [[ -n ${FIRST_INSTALL:-} ]]; then
    step "Creating the first administrator"
    if [[ ! -t 0 ]]; then
      echo "No terminal to ask for a password: run 'sudo lumen create-admin' later."
      return
    fi
    if [[ -z $ADMIN_EMAIL ]]; then
      read -rp "First administrator's email: " ADMIN_EMAIL
    fi
    as_lumen create-admin --email "$ADMIN_EMAIL" ||
      echo "WARNING: no admin created; run 'sudo lumen create-admin' later."
  fi
}

install_services() {
  step "Starting lumen-api and lumen-worker (systemd)"
  install -m 0644 "$HERE/lumen-api.service" "$HERE/lumen-worker.service" /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable lumen-worker.service lumen-api.service
  systemctl restart lumen-worker.service lumen-api.service
}

install_caddy_site() {
  step "Configuring Caddy for https://$DOMAIN"
  if [[ -n $TLS_CERT ]]; then
    install -d -m 0750 -o root -g caddy "$CADDY_TLS_DIR"
    install -m 0640 -o root -g caddy "$TLS_CERT" "$CADDY_TLS_DIR/cert.pem"
    install -m 0640 -o root -g caddy "$TLS_KEY" "$CADDY_TLS_DIR/key.pem"
  fi
  if [[ -f $CADDYFILE ]] && ! grep -q "$CADDY_MARKER" "$CADDYFILE"; then
    local saved
    saved="$CADDYFILE.before-lumen-$(date +%Y%m%d-%H%M%S)"
    cp -p "$CADDYFILE" "$saved"
    echo "Saved the previous Caddyfile as $saved."
  fi
  render_caddyfile >"$CADDYFILE"
  systemctl enable caddy.service
  systemctl reload-or-restart caddy.service ||
    fail "Caddy did not accept the new Caddyfile: see 'journalctl -u caddy -n 50'."
}

wait_for_lumen() {
  step "Waiting for Lumen to answer (the first start loads the AI models)"
  local _
  for _ in $(seq 1 60); do
    if curl -fsS http://127.0.0.1:8600/healthz >/dev/null 2>&1; then
      echo "lumen-api is up."
      return
    fi
    sleep 5
  done
  fail "lumen-api did not answer within 5 minutes: see 'journalctl -u lumen-api -n 100'."
}

summary() {
  echo
  echo "Lumen is installed."
  echo "  Open:      https://$DOMAIN"
  if [[ -z $TLS_CERT ]]; then
    echo "  Browsers trust it after you install Caddy's root certificate on each computer:"
    echo "             /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt"
  fi
  echo "  Status:    systemctl status lumen-api lumen-worker caddy"
  echo "  Logs:      journalctl -u lumen-api -u lumen-worker -f"
  echo "  Commands:  sudo lumen doctor | sudo lumen create-admin"
  echo "  Upgrade:   sudo lumen-upgrade lumen-<version>-py3-none-any.whl"
  echo "  Chat model: portal > AI models (a hosted model, or Ollama: docs/install/vm.md)."
}

main() {
  parse_options "$@"
  if [[ $PRINT_CADDYFILE -eq 1 ]]; then
    render_caddyfile
    exit 0
  fi
  check_system
  if [[ ! -f $CONFIG ]]; then
    FIRST_INSTALL=1
  fi
  install_packages
  create_user_and_folders
  install_code
  configure_postgres
  init_lumen
  check_setup
  create_first_admin
  install_services
  install_caddy_site
  wait_for_lumen
  summary
}

main "$@"
