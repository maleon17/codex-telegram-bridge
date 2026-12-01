#!/usr/bin/env bash
# Unattended setup inputs: BOT_TOKEN, OWNER_ID, CODEX_CWD, CODEX_SANDBOX,
# SERVICE_NAME, LOCAL_BOT_API_SETUP=y|n, ENABLE_ISOLATION=y|n,
# TENANT_HELPER_DIR, RELAY_BRIDGE_DIR.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

die() { echo "ERROR: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "$1 not found"; }
as_root() { if [[ $EUID -eq 0 ]]; then "$@"; else sudo "$@"; fi; }
ask_required() {
    local variable="$1" prompt="$2" secret="${3:-false}" value="${!1:-}"
    if [[ -z "$value" ]]; then
        [[ -t 0 ]] || die "$variable is required when setup.sh is run without a terminal"
        if "$secret"; then read -r -s -p "$prompt" value; echo
        else read -r -p "$prompt" value; fi
    fi
    printf -v "$variable" '%s' "$value"
}
ask_default() {
    local variable="$1" prompt="$2" fallback="$3" value="${!1:-}"
    if [[ -z "$value" && -t 0 ]]; then read -r -p "$prompt" value; fi
    printf -v "$variable" '%s' "${value:-$fallback}"
}
env_file_set() {
    local key="$1" value="$2" line found=false tmp
    tmp="$(mktemp .env.XXXXXX)"
    while IFS= read -r line || [[ -n "$line" ]]; do
        if [[ "$line" == "$key="* ]]; then
            if ! "$found"; then printf '%s=%s\n' "$key" "$value"; found=true; fi
        else
            printf '%s\n' "$line"
        fi
    done < .env > "$tmp"
    if ! "$found"; then printf '%s=%s\n' "$key" "$value" >> "$tmp"; fi
    chmod 600 "$tmp"
    mv "$tmp" .env
}
env_file_get() {
    local file="$1" key="$2" line value=""
    [[ -f "$file" ]] || { printf '%s' "$value"; return; }
    while IFS= read -r line || [[ -n "$line" ]]; do
        if [[ "$line" == "$key="* ]]; then value="${line#*=}"; fi
    done < "$file"
    printf '%s' "$value"
}
normalise_api_url() {
    local value="$1"
    while [[ "$value" == */ ]]; do value="${value%/}"; done
    [[ -z "$value" || "$value" =~ ^https?://[^/]+(:[0-9]+)?$ ]] || die "TELEGRAM_API_URL must be an HTTP(S) base URL without a path"
    printf '%s' "$value"
}
is_local_api_url() {
    local authority="${1#*://}" host
    authority="${authority%%/*}"
    host="${authority%%:*}"
    [[ "${host,,}" != "api.telegram.org" ]]
}
check_telegram_token() {
    local api_base="$1"
    TELEGRAM_TOKEN_TO_CHECK="$BOT_TOKEN" TELEGRAM_API_BASE_TO_CHECK="$api_base" python3 - <<'PY'
import json, os, urllib.request
base = os.environ["TELEGRAM_API_BASE_TO_CHECK"] or "https://api.telegram.org"
token = os.environ["TELEGRAM_TOKEN_TO_CHECK"]
try:
    with urllib.request.urlopen(f"{base}/bot{token}/getMe", timeout=15) as response:
        result = json.load(response)
except Exception as exc:
    raise SystemExit(f"Telegram token check failed: {exc}")
if not result.get("ok"):
    raise SystemExit("Telegram rejected this bot token")
print("Telegram bot token: valid (@%s)" % result["result"].get("username", "unknown"))
PY
}
REINSTALL=false
while [[ $# -gt 0 ]]; do
    case "$1" in
        --reinstall) REINSTALL=true ;;
        -h|--help) echo "Usage: ./setup.sh [--reinstall]"; exit 0 ;;
        *) die "Unknown option: $1" ;;
    esac
    shift
done

if [[ -e .env ]]; then
    if ! "$REINSTALL"; then
        die "installation already exists (.env). Rerun with --reinstall; it will update managed .env keys, whitelist permissions and account-directory permissions."
    fi
    echo "Reinstall requested: managed .env keys will be updated; whitelist.txt and accounts/ permissions will be reset."
fi

echo "== Codex Telegram Bot setup =="
need python3
need systemctl
[[ $EUID -eq 0 ]] || need sudo

CODEX_BIN="$(command -v codex || true)"
if [[ -z "$CODEX_BIN" && -x "$HOME/.local/bin/codex" ]]; then
    CODEX_BIN="$HOME/.local/bin/codex"
fi
[[ -n "$CODEX_BIN" ]] || die "Codex CLI not found. Install it, then rerun setup."
echo "Codex: $($CODEX_BIN --version)"

if ! "$CODEX_BIN" login status >/dev/null 2>&1; then
    echo "The owner's Codex account is not logged in."
    echo "Run: codex login"
    exit 1
fi
echo "Owner Codex account: authenticated"

EXISTING_API_URL=""
if [[ -f .env ]]; then
    EXISTING_API_URL="$(sed -n 's/^TELEGRAM_API_URL=//p' .env | tail -n 1)"
fi
ask_required BOT_TOKEN "Telegram bot token (from @BotFather): " true
[[ "$BOT_TOKEN" =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] || die "Bot token format is invalid"
ask_required OWNER_ID "Owner Telegram numeric ID: "
[[ "$OWNER_ID" =~ ^[0-9]+$ ]] || die "OWNER_ID must be numeric"

ask_default CODEX_CWD "Default Codex workspace [$HOME]: " "$HOME"
[[ -d "$CODEX_CWD" ]] || die "Workspace does not exist: $CODEX_CWD"
CODEX_CWD="$(cd "$CODEX_CWD" && pwd)"

ask_default CODEX_SANDBOX "Default sandbox (read-only/workspace-write/danger-full-access) [danger-full-access]: " danger-full-access
case "$CODEX_SANDBOX" in
    read-only|workspace-write|danger-full-access) ;;
    *) die "Unknown sandbox: $CODEX_SANDBOX" ;;
esac

ask_default SERVICE_NAME "systemd service name [codex-telegram-bot]: " codex-telegram-bot
[[ "$SERVICE_NAME" =~ ^[A-Za-z0-9_.@-]+$ ]] || die "Invalid service name"

INSTALL_USER="$(id -un)"
INSTALL_DIR="$SCRIPT_DIR"
UNIT_DESTINATION="/etc/systemd/system/${SERVICE_NAME}.service"
if [[ -f "$UNIT_DESTINATION" ]]; then
    INSTALLED_DIRECTORY="$(sed -n 's/^WorkingDirectory=//p' "$UNIT_DESTINATION" | tail -n 1)"
    if [[ "$INSTALLED_DIRECTORY" != "$INSTALL_DIR" ]]; then
        die "$UNIT_DESTINATION belongs to WorkingDirectory '$INSTALLED_DIRECTORY', not '$INSTALL_DIR'. Choose another service name."
    fi
fi

# A local URL supplied by the caller can't be used before this bot has been
# logged out of the cloud.  A URL persisted in .env is safe to use: it records
# a completed earlier switch.
EXISTING_API_URL="$(normalise_api_url "$EXISTING_API_URL")"
REQUESTED_API_URL="$(normalise_api_url "${TELEGRAM_API_URL:-}")"
TELEGRAM_API_URL="$EXISTING_API_URL"
check_telegram_token "$TELEGRAM_API_URL"
LOCAL_SWITCH_REQUIRED=false
if [[ -z "$EXISTING_API_URL" ]]; then
    TELEGRAM_API_URL="$REQUESTED_API_URL"
fi
if [[ -n "$TELEGRAM_API_URL" && -z "$EXISTING_API_URL" ]] && is_local_api_url "$TELEGRAM_API_URL"; then
    LOCAL_SWITCH_REQUIRED=true
fi

if [[ -z "$TELEGRAM_API_URL" ]]; then
    LOCAL_SETUP="${LOCAL_BOT_API_SETUP:-}"
    if [[ -z "$LOCAL_SETUP" && -t 0 ]]; then
        read -r -p "Local Bot API server (files up to 2 GB; otherwise 20 MB)? api_id/api_hash are available at my.telegram.org. Leave empty to skip [y/N]: " LOCAL_SETUP
    fi
    if [[ "$LOCAL_SETUP" =~ ^[Yy]([Ee][Ss])?$|^1$ ]]; then
        INSTALLER="$SCRIPT_DIR/scripts/install-local-bot-api.sh"
        [[ -x "$INSTALLER" ]] || die "Local Bot API installer is missing or not executable: $INSTALLER"
        if [[ ! -t 0 && "${LOCAL_BOT_API_LOGOUT_CONFIRM:-}" != "yes" ]]; then
            die "LOCAL_BOT_API_LOGOUT_CONFIRM=yes is required without a terminal before the irreversible cloud logOut step"
        fi
        INSTALL_OUTPUT_FILE="$(mktemp "${TMPDIR:-/tmp}/local-bot-api-install.XXXXXX")"
        set +e
        if [[ ! -t 0 ]]; then
            "$INSTALLER" --yes | tee "$INSTALL_OUTPUT_FILE"
        else
            "$INSTALLER" | tee "$INSTALL_OUTPUT_FILE"
        fi
        INSTALL_PIPE_STATUS=("${PIPESTATUS[@]}")
        set -e
        if [[ "${INSTALL_PIPE_STATUS[0]}" -ne 0 || "${INSTALL_PIPE_STATUS[1]}" -ne 0 ]]; then
            rm -f "$INSTALL_OUTPUT_FILE"
            die "Local Bot API installer failed"
        fi
        TELEGRAM_API_URL="$(sed -n 's/^LOCAL_BOT_API_URL=//p' "$INSTALL_OUTPUT_FILE" | tail -n 1)"
        rm -f "$INSTALL_OUTPUT_FILE"
        TELEGRAM_API_URL="$(normalise_api_url "$TELEGRAM_API_URL")"
        [[ -n "$TELEGRAM_API_URL" ]] || die "Local Bot API installer did not return a URL"
        LOCAL_SWITCH_REQUIRED=true
    else
        echo "WARNING: without a local Bot API server, the bot can receive files only up to 20 MB."
    fi
fi

if "$LOCAL_SWITCH_REQUIRED"; then
    SWITCHER="$SCRIPT_DIR/scripts/switch-to-local-bot-api.sh"
    [[ -x "$SWITCHER" ]] || die "Local Bot API switcher is missing or not executable: $SWITCHER"
    BOT_TOKEN="$BOT_TOKEN" "$SWITCHER" "$TELEGRAM_API_URL"
fi

# --- optional tenant isolation and shared relay delegation ------------------
TENANT_HELPER_DIR="${TENANT_HELPER_DIR:-/usr/local/sbin}"
RELAY_BRIDGE_DIR="${RELAY_BRIDGE_DIR:-/var/lib/telegram-ai/relay/_bridge/codex}"
ISOLATION_SELECTED=false
if [[ -x "$TENANT_HELPER_DIR/tenant-provision" && -x "$TENANT_HELPER_DIR/tenant-run" && -x "$TENANT_HELPER_DIR/tenant-role" ]]; then
    ask_default ENABLE_ISOLATION "Enable tenant isolation (BRIDGE_ISOLATION=on)? [y/N] " n
    if [[ "$ENABLE_ISOLATION" =~ ^[Yy]$ ]]; then
        ISOLATION_SELECTED=true
        echo "Warning: isolation runs every allowed person, including the owner, under their own Unix user."
        echo "The owner must have an administrator tenant role."
        if [[ $EUID -eq 0 ]]; then
            ROLE_LIST="$("$TENANT_HELPER_DIR/tenant-role" list 2>/dev/null || true)"
        else
            ROLE_LIST="$(sudo -n "$TENANT_HELPER_DIR/tenant-role" list 2>/dev/null || true)"
        fi
        if ! ROLE_LIST="$ROLE_LIST" python3 - "$OWNER_ID" <<'PY'
import json, os, sys
try:
    roles = json.loads(os.environ["ROLE_LIST"])
    admins = roles["static"] + roles["dynamic"]
    raise SystemExit(0 if sys.argv[1] in map(str, admins) else 1)
except (ValueError, KeyError, TypeError):
    raise SystemExit(1)
PY
        then
            echo "Warning: owner ID $OWNER_ID was not found in tenant-role list (or the list could not be read)."
            echo "Grant the administrator role before using isolation: sudo $TENANT_HELPER_DIR/tenant-role grant $OWNER_ID"
        fi
        if [[ -d /var/lib/telegram-ai && "$(stat -c %a /var/lib/telegram-ai)" != 711 ]]; then
            echo "Warning: relay parent needs mode 0711: chmod 0711 /var/lib/telegram-ai"
        fi
    fi
fi

DELEGATE_SELECTED=false
if [[ -d "$RELAY_BRIDGE_DIR" ]]; then
    BRIDGE_GROUPS="$(id -nG "$INSTALL_USER" 2>/dev/null || true)"
    if [[ " $BRIDGE_GROUPS " == *" telegram-relay "* ]]; then
        DELEGATE_SELECTED=true
    else
        echo "Warning: bridge service user '$INSTALL_USER' cannot use $RELAY_BRIDGE_DIR without the telegram-relay group."
        echo "Add it with: usermod -aG telegram-relay $INSTALL_USER"
    fi
fi

PEOPLE_FILE="${BRIDGE_PEOPLE_FILE:-$(env_file_get .env BRIDGE_PEOPLE_FILE)}"
PEOPLE_FILE="${PEOPLE_FILE:-/var/lib/telegram-people/people.json}"
PEOPLE_DIR="$(dirname "$PEOPLE_FILE")"
if [[ -d "$PEOPLE_DIR" && ! -w "$PEOPLE_DIR" ]]; then
    echo "Warning: bridge service user '$INSTALL_USER' cannot write the people registry directory $PEOPLE_DIR (BRIDGE_PEOPLE_FILE)."
fi

umask 077
touch .env
env_file_set TELEGRAM_BOT_TOKEN "$BOT_TOKEN"
env_file_set OWNER_ID "$OWNER_ID"
env_file_set CODEX_CWD "$CODEX_CWD"
env_file_set CODEX_SANDBOX "$CODEX_SANDBOX"
env_file_set CODEX_BOT_STATE_FILE "$INSTALL_DIR/state.json"
env_file_set CODEX_BOT_WHITELIST_FILE "$INSTALL_DIR/whitelist.txt"
env_file_set CODEX_BOT_ACCOUNTS_DIR "$INSTALL_DIR/accounts"
env_file_set CODEX_BOT_RESTART_FILE "$INSTALL_DIR/restart.request"
env_file_set CODEX_BOT_SERVICE_NAME "$SERVICE_NAME"
if [[ -n "$TELEGRAM_API_URL" ]]; then env_file_set TELEGRAM_API_URL "$TELEGRAM_API_URL"; fi
if "$ISOLATION_SELECTED"; then
    env_file_set BRIDGE_ISOLATION on
    env_file_set BRIDGE_ISOLATE_OWNER on
fi
if "$DELEGATE_SELECTED"; then env_file_set BRIDGE_DELEGATE_DIR "$RELAY_BRIDGE_DIR"; fi
chmod 600 .env
touch whitelist.txt
chmod 600 whitelist.txt
mkdir -p accounts
chmod 700 accounts

UNIT_FILE="$(mktemp "/tmp/${SERVICE_NAME}.service.XXXXXX")"
trap 'rm -f "$UNIT_FILE"' EXIT
sed \
    -e "s|__USER__|${INSTALL_USER}|g" \
    -e "s|__HOME__|${HOME}|g" \
    -e "s|__INSTALL_DIR__|${INSTALL_DIR}|g" \
    codex-telegram-bot.service.example > "$UNIT_FILE"

python3 -m py_compile bot.py app_server.py telegram_format.py telegram_actions_link.py delegate_to_claude_mcp.py
echo "Installing /etc/systemd/system/${SERVICE_NAME}.service (sudo required)"
as_root install -m 0644 "$UNIT_FILE" "/etc/systemd/system/${SERVICE_NAME}.service"
as_root systemctl daemon-reload
as_root systemctl enable "${SERVICE_NAME}.service"
# restart, not just start: a --reinstall must pick up the new .env.
as_root systemctl restart "${SERVICE_NAME}.service"

echo
as_root systemctl --no-pager --full status "${SERVICE_NAME}.service" || true
# --- component registry -----------------------------------------------------
# Lets the other Telegram AI parts on this host (the second bridge, ClaudeAsk,
# CodexAsk) find this one without guessing directory names. Optional: nothing
# here depends on it. Format: telegram-ai-core's README.
register_component() {  # register_component NAME PATH UNIT
    python3 - "$1" "$2" "$3" <<'REG' || echo "note: could not update the component registry (optional)"
import fcntl, json, os, sys
name, path, unit = sys.argv[1:4]
base = os.environ.get("TELEGRAM_AI_CONFIG_DIR") or os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "telegram-ai")
os.makedirs(base, mode=0o700, exist_ok=True)
lock = os.open(os.path.join(base, ".registry.lock"), os.O_RDWR | os.O_CREAT, 0o600)
fcntl.flock(lock, fcntl.LOCK_EX)
target = os.path.join(base, "registry.json")
try:
    with open(target, encoding="utf-8") as handle:
        components = json.load(handle)["components"]
    if not isinstance(components, dict):
        components = {}
except (OSError, ValueError, KeyError, TypeError):
    components = {}
entry = components.get(name) if isinstance(components.get(name), dict) else {}
entry.update(path=path, unit=unit)
components[name] = entry
tmp = target + ".tmp"
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as handle:
    json.dump({"version": 1, "components": components}, handle, indent=2, sort_keys=True, ensure_ascii=False)
    handle.write("\n")
os.replace(tmp, target)
REG
}
register_component codex-bridge "$INSTALL_DIR" "${SERVICE_NAME}.service"

echo
echo "Installed."
echo "Logs:      journalctl -u ${SERVICE_NAME}.service -f"
echo "Restart:   $INSTALL_DIR/request-restart"
echo "Whitelist: $INSTALL_DIR/whitelist.txt (one Telegram ID per line; no restart needed)"

# --- optional: example personality file -----------------------------------
if [ -t 0 ] && [ -f "$SCRIPT_DIR/personality.example.md" ]; then
    echo
    echo "The bridged assistant has no voice of its own beyond your AGENTS.md."
    echo "personality.example.md in this repo is a starting point you can install."
    read -rp "Install it to  [1] ~/.codex/AGENTS.md  [2] $CODEX_CWD/AGENTS.md  [3] a path you choose  [4] skip : " P_CHOICE || P_CHOICE=4
    case "${P_CHOICE:-4}" in
        1) P_DEST="$HOME/.codex/AGENTS.md" ;;
        2) P_DEST="${CODEX_CWD:-$HOME}/AGENTS.md" ;;
        3) read -rp "Path for the personality file: " P_DEST || P_DEST="" ;;
        *) P_DEST="" ;;
    esac
    if [ -n "${P_DEST:-}" ]; then
        P_REAL="$(readlink -f "$P_DEST" 2>/dev/null || true)"
        echo "Personality destination: $P_DEST"
        if [ -L "$P_DEST" ] || [ -e "$P_DEST" ]; then
            echo "Existing personality target: ${P_REAL:-$P_DEST}"
            read -r -p "Append the example personality to this target? [y/N] " P_CONFIRM || P_CONFIRM=""
            [[ "$P_CONFIRM" =~ ^[Yy]([Ee][Ss])?$ ]] || { echo "Personality installation skipped."; P_DEST=""; }
        else
            echo "Resolved personality target: ${P_REAL:-$P_DEST}"
        fi
    fi
    if [ -n "${P_DEST:-}" ]; then
        mkdir -p "$(dirname "$P_DEST")"
        P_BODY="$(sed '/^<!--/,/-->/d' "$SCRIPT_DIR/personality.example.md")"
        if [ -f "$P_DEST" ] && grep -q 'BEGIN personality.example' "$P_DEST"; then
            echo "$P_DEST already has a personality.example block - left as is."
        else
            {
                [ -f "$P_DEST" ] && printf '\n'
                printf '<!-- BEGIN personality.example -->\n'
                printf '%s\n' "$P_BODY"
                printf '<!-- END personality.example -->\n'
            } >> "$P_DEST"
            echo "Installed the example personality to $P_DEST"
        fi
    fi
fi

# --- optional: graphify code-map -------------------------------------------
# graphify (PyPI package "graphifyy", github.com/Graphify-Labs/graphify) turns
# this repo into a queryable knowledge graph under graphify-out/. Optional.
setup_graphify() {
    local platform="$1"
    if command -v graphify >/dev/null 2>&1; then
        echo "graphify: already on PATH ($(command -v graphify))"
    elif command -v uv >/dev/null 2>&1; then
        uv tool install graphifyy || { echo "graphify: install failed, skipping"; return 0; }
    elif command -v pipx >/dev/null 2>&1; then
        pipx install graphifyy || { echo "graphify: install failed, skipping"; return 0; }
    else
        echo "graphify: needs 'uv' or 'pipx' to install - skipping"
        return 0
    fi
    graphify install --platform "$platform" >/dev/null 2>&1 || true
    graphify update . >/dev/null 2>&1 || true
    echo "graphify: code map built under graphify-out/ (re-run 'graphify update .' after edits;"
    echo "          a post-commit hook keeps it fresh if graphify installed one)"
}

if [ -t 0 ]; then
    read -rp "Set up the graphify code-map for this repo? [y/N] " _SETUP_GRAPHIFY || _SETUP_GRAPHIFY=""
    case "${_SETUP_GRAPHIFY:-}" in
        [Yy]*) setup_graphify "codex" ;;
    esac
fi
