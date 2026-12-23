#!/usr/bin/env bash
set -euo pipefail

FOLIO_WORKSPACE="${FOLIO_WORKSPACE:-}"
if [[ "$(uname -s)" == "Darwin" ]]; then
  DEFAULT_LOG_DIR="${HOME}/Library/Logs/Folio"
else
  DEFAULT_LOG_DIR="${XDG_STATE_HOME:-${HOME}/.local/state}/folio"
fi
FOLIO_LOG_DIR="${FOLIO_LOG_DIR:-$DEFAULT_LOG_DIR}"
FOLIO_LOG_FILE="${FOLIO_LOG_FILE:-${FOLIO_LOG_DIR}/headless-mcp.log}"

usage() {
  cat <<'EOF'
Usage: folio-mcp-daemon.sh {start|status|stop}

Environment:
  FOLIO_WORKSPACE    Registered Folio workspace root (required)
  FOLIO_AUTH_TOKEN   Required for start. Must be at least 32 characters.
  FOLIO_LOG_FILE     Server log path (default: ~/Library/Logs/Folio/headless-mcp.log)

The token is inherited by the server process and is never written by this script.
EOF
}

fail() {
  printf 'folio-mcp-daemon: %s\n' "$*" >&2
  exit 1
}

workspace_dir() {
  [[ -n "$FOLIO_WORKSPACE" ]] || fail "set FOLIO_WORKSPACE to the registered candidate workspace root"
  [[ -d "$FOLIO_WORKSPACE" ]] || fail "workspace does not exist: $FOLIO_WORKSPACE"
  [[ ! -L "$FOLIO_WORKSPACE" ]] || fail "workspace path must not be a symlink: $FOLIO_WORKSPACE"
  (cd "$FOLIO_WORKSPACE" && pwd -P)
}

folio_status() {
  (cd "$WORKSPACE" && folio daemon status)
}

process_is_running() {
  local process_state
  process_state="$(ps -p "$1" -o stat= 2>/dev/null | tr -d '[:space:]')"
  [[ -n "$process_state" && "$process_state" != *Z* ]]
}

case "${1:-}" in
  start|status|stop) ACTION="$1" ;;
  *) usage >&2; exit 2 ;;
esac

WORKSPACE="$(workspace_dir)"

case "$ACTION" in
  status)
    folio_status
    ;;
  start)
    if [[ -z "${FOLIO_AUTH_TOKEN:-}" || ${#FOLIO_AUTH_TOKEN} -lt 32 ]]; then
      fail "set FOLIO_AUTH_TOKEN to a secret of at least 32 characters before starting"
    fi
    if folio_status >/dev/null 2>&1; then
      printf 'Folio headless MCP daemon is already running.\n'
      folio_status
      exit 0
    fi

    umask 077
    mkdir -p "$(dirname "$FOLIO_LOG_FILE")"
    : >"$FOLIO_LOG_FILE"
    chmod 600 "$FOLIO_LOG_FILE"

    (
      cd "$WORKSPACE"
      export FOLIO_AUTH_TOKEN
      nohup folio serve >>"$FOLIO_LOG_FILE" 2>&1 </dev/null &
      server_pid=$!

      for _ in {1..30}; do
        if folio daemon status >/dev/null 2>&1; then
          printf 'Folio headless MCP daemon is ready.\n'
          folio daemon status
          port="$(sed -n 's/^FOLIO_PORT=//p' "$FOLIO_LOG_FILE" | tail -n 1)"
          if [[ "$port" =~ ^[0-9]+$ ]]; then
            printf 'MCP endpoint: http://127.0.0.1:%s/api/v1/mcp\n' "$port"
          else
            printf 'MCP port is not in the log yet. See %s\n' "$FOLIO_LOG_FILE"
          fi
          exit 0
        fi
        if ! kill -0 "$server_pid" 2>/dev/null; then
          printf 'Folio server exited before becoming ready. Recent log output follows.\n' >&2
          tail -n 40 "$FOLIO_LOG_FILE" >&2 || true
          exit 1
        fi
        sleep 1
      done

      printf 'Timed out waiting for Folio daemon readiness. Stopping the server.\n' >&2
      kill -TERM "$server_pid" 2>/dev/null || true
      wait "$server_pid" 2>/dev/null || true
      tail -n 40 "$FOLIO_LOG_FILE" >&2 || true
      exit 1
    )
    ;;
  stop)
    daemon_status=''
    status_result=0
    daemon_status="$(folio_status 2>&1)" || status_result=$?
    if [[ "$daemon_status" == *"state: absent"* ]]; then
      printf 'Folio headless MCP daemon is not running.\n'
      exit 0
    fi
    if [[ "$status_result" -ne 0 ]]; then
      printf '%s\n' "$daemon_status" >&2
      fail "could not inspect daemon status"
    fi
    daemon_pid="$(printf '%s\n' "$daemon_status" | awk '$1 == "pid:" { print $2; exit }')"
    [[ "$daemon_pid" =~ ^[0-9]+$ ]] || fail "Folio did not report a valid daemon PID"

    stop_output=''
    stop_status=0
    stop_output="$(cd "$WORKSPACE" && folio daemon stop 2>&1)" || stop_status=$?
    [[ -z "$stop_output" ]] || printf '%s\n' "$stop_output"

    # Folio can drop the daemon descriptor before its serving process exits.
    # Give the graceful request a short window, then use the documented
    # SIGTERM and SIGINT drain paths against the exact reported PID.
    for _ in {1..5}; do
      if ! process_is_running "$daemon_pid"; then
        break
      fi
      sleep 1
    done
    if process_is_running "$daemon_pid"; then
      kill -TERM "$daemon_pid" 2>/dev/null || true
    fi
    for _ in {1..5}; do
      if ! process_is_running "$daemon_pid"; then
        break
      fi
      sleep 1
    done
    if process_is_running "$daemon_pid"; then
      kill -INT "$daemon_pid" 2>/dev/null || true
    fi

    for _ in {1..30}; do
      daemon_status=''
      status_result=0
      daemon_status="$(folio_status 2>&1)" || status_result=$?
      if [[ "$daemon_status" == *"state: absent"* ]] && ! process_is_running "$daemon_pid"; then
        printf 'Folio headless MCP daemon stopped.\n'
        exit 0
      fi
      sleep 1
    done
    if [[ "$status_result" -ne 0 && "$daemon_status" != *"state: absent"* ]]; then
      printf '%s\n' "$daemon_status" >&2
    fi
    if [[ "$stop_status" -ne 0 ]]; then
      fail "folio daemon stop returned status $stop_status and the daemon process did not exit within 30 seconds"
    fi
    fail "daemon process did not exit within 30 seconds"
    ;;
esac
