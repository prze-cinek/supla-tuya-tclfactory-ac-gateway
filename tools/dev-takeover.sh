#!/usr/bin/env bash
# Take an air conditioner from the gateway on the NAS for a while and give it
# back at the end, also after Ctrl+C or an error. A Tuya unit takes one local
# connection at a time, so a test gateway (or a capture) on this computer and
# the NAS cannot both talk to it.
#
#   tools/dev-takeover.sh api --nas http://192.0.2.20:8080 --device test-ac-1 \
#       [--minutes 30] [-- command ...]
#       The NAS gateway pauses only this device (panel API, 0.1.15 or later);
#       the other units keep working. The pause is renewed while the command
#       runs; if this computer goes away, the NAS connects again by itself
#       after --minutes. The panel password comes from NAS_PANEL_PASSWORD or
#       is asked for; it never goes on a command line.
#
#   tools/dev-takeover.sh ssh --host user@nas [--container supla-tuya-gateway] \
#       [-- command ...]
#       Any gateway version: stops the whole container over SSH and starts
#       it again at the end (every unit is off SUPLA meanwhile).
#
# Without a command the script waits for Enter. Example:
#   tools/dev-takeover.sh api --nas http://192.0.2.20:8080 --device test-ac-1 \
#       -- docker compose -f docker-compose.yml up
set -euo pipefail

usage() {
  sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
}

[[ $# -ge 1 ]] || usage
mode=$1
shift
nas="" device="" minutes=30 host="" container="supla-tuya-gateway"
while [[ $# -gt 0 ]]; do
  case $1 in
    --nas) nas=${2%/}; shift 2 ;;
    --device) device=$2; shift 2 ;;
    --minutes) minutes=$2; shift 2 ;;
    --host) host=$2; shift 2 ;;
    --container) container=$2; shift 2 ;;
    --) shift; break ;;
    -h|--help) usage ;;
    *) echo "unknown option: $1" >&2; usage ;;
  esac
done

run_command() {
  if [[ $# -gt 0 ]]; then
    "$@"
  else
    read -r -p "The unit is yours. Press Enter to give it back... " _
  fi
}

case $mode in
  ssh)
    [[ -n $host ]] || { echo "--host is required" >&2; exit 2; }
    give_back() {
      echo "starting $container on $host"
      # shellcheck disable=SC2029  # the quoted name is meant to expand here
      ssh "$host" "docker start $(printf %q "$container")" >/dev/null
    }
    echo "stopping $container on $host"
    # shellcheck disable=SC2029
    ssh "$host" "docker stop $(printf %q "$container")" >/dev/null
    trap give_back EXIT
    trap 'exit 130' INT TERM
    run_command "$@"
    ;;

  api)
    [[ -n $nas && -n $device ]] || { echo "--nas and --device are required" >&2; exit 2; }
    if ! [[ $minutes =~ ^[0-9]+$ ]] || ((minutes < 1 || minutes > 720)); then
      echo "--minutes must be 1-720" >&2
      exit 2
    fi
    password=${NAS_PANEL_PASSWORD:-}
    if [[ -z $password ]]; then
      read -r -s -p "Panel password of $nas: " password
      echo
    fi
    work=$(mktemp -d)
    chmod 700 "$work"
    trap 'rm -rf "$work"' EXIT
    renewer=""
    # The password and the token stay in files of mode 0600, not in argv.
    printf '%s' "$password" | python3 -c \
      'import json, sys; print(json.dumps({"password": sys.stdin.read()}))' > "$work/login.json"
    unset password
    common=(-sS --fail-with-body -H "X-Requested-With: gateway-panel" -H "Origin: $nas"
      -H "Content-Type: application/json")
    token_header() {  # the answer of a login or refresh in $1 -> $work/auth.next
      python3 -c 'import json, sys; print("Authorization: Bearer " + json.load(sys.stdin)["token"])' \
        < "$1" > "$work/auth.next" 2>/dev/null
    }
    if ! curl "${common[@]}" --data-binary "@$work/login.json" -o "$work/answer.json" \
      "$nas/api/v1/auth/login" || ! token_header "$work/answer.json"; then
      echo "login to $nas refused: $(cat "$work/answer.json" 2>/dev/null)" >&2
      exit 1
    fi
    mv "$work/auth.next" "$work/auth.header"
    rm -f "$work/login.json" "$work/answer.json"
    refresh() {  # a token lasts 2 h: a new one before each renewal
      curl "${common[@]}" -H "@$work/auth.header" -X POST -o "$work/refresh.json" \
        "$nas/api/v1/auth/refresh" && token_header "$work/refresh.json" \
        && mv "$work/auth.next" "$work/auth.header"
    }
    pause() {  # $1: minutes or null
      curl "${common[@]}" -H "@$work/auth.header" --data-binary "{\"minutes\": $1}" \
        "$nas/api/v1/devices/$device/pause" >/dev/null
    }
    give_back() {
      if [[ -n $renewer ]]; then
        kill "$renewer" 2>/dev/null || true
      fi
      echo "the NAS connects to $device again"
      pause null || echo "could not reach the NAS: it connects by itself within $minutes min" >&2
      rm -rf "$work"
    }
    pause "$minutes"
    trap give_back EXIT
    trap 'exit 130' INT TERM
    every=$((minutes * 30 < 1800 ? minutes * 30 : 1800))
    every=${DEV_TAKEOVER_RENEW_S:-$every}  # tests only
    echo "$device paused on the NAS (renewed every $every s while you work)"
    (
      nap=""
      trap 'kill "$nap" 2>/dev/null; exit 0' TERM
      while true; do
        sleep "$every" &
        nap=$!
        wait "$nap"
        if ! { refresh && pause "$minutes"; }; then
          echo "could not renew the pause; the NAS connects again within $minutes min" >&2
        fi
      done
    ) &
    renewer=$!
    run_command "$@"
    ;;

  *) usage ;;
esac
