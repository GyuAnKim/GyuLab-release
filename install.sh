#!/usr/bin/env bash
# GyuLab installer and operations entrypoint.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"

usage() {
  cat >&2 <<'EOF'
Usage:
  bash install.sh --check /path/to/site-settings.json
  bash install.sh --prepare /path/to/site-settings.json /new/staging/path
  bash install.sh --version | --status | --doctor
  bash install.sh --backup [/optional/backup/dir]
  bash install.sh --apply /path/to/site-settings.json /path/to/staging
  bash install.sh --update [/path/to/source]
  bash install.sh --rollback [--snapshot /path/to/snapshot]
  bash install.sh --uninstall [--purge-data --confirm-purge DELETE-GYULAB-DATA]
EOF
}

if [[ $# -lt 1 ]]; then
  usage
  exit 2
fi

CMD="$1"
shift

require_regular_file() {
  local target="$1"
  if [[ ! -f "$target" || -L "$target" ]]; then
    printf '%s\n' 'Expected a regular site settings file.' >&2
    exit 2
  fi
}

cd -- "$ROOT"

case "$CMD" in
  --check)
    [[ $# -eq 1 ]] || { usage; exit 2; }
    require_regular_file "$1"
    CONFIG="$(realpath -- "$1")"
    python3 -m installer.preflight "$CONFIG"
    printf '%s\n' 'Preflight passed.'
    ;;
  --prepare)
    [[ $# -eq 2 ]] || { usage; exit 2; }
    require_regular_file "$1"
    CONFIG="$(realpath -- "$1")"
    OUTPUT="$(realpath -m -- "$2")"
    python3 -m installer.prepare "$CONFIG" "$OUTPUT"
    ;;
  --version)
    [[ $# -eq 0 ]] || { usage; exit 2; }
    python3 -m installer.ops version
    ;;
  --status)
    [[ $# -eq 0 ]] || { usage; exit 2; }
    python3 -m installer.ops status
    ;;
  --doctor)
    [[ $# -eq 0 ]] || { usage; exit 2; }
    python3 -m installer.ops doctor
    ;;
  --backup)
    if [[ $# -eq 0 ]]; then
      python3 -m installer.ops backup
    elif [[ $# -eq 1 ]]; then
      python3 -m installer.ops backup --output-dir "$(realpath -m -- "$1")"
    else
      usage; exit 2
    fi
    ;;
  --apply)
    [[ $# -ge 2 ]] || { usage; exit 2; }
    require_regular_file "$1"
    CONFIG="$(realpath -- "$1")"
    STAGE="$(realpath -- "$2")"
    shift 2
    if [[ "${1:-}" == "--allow-unverified-vm" ]]; then shift; fi
    python3 -m installer.install_engine "$CONFIG" "$STAGE" "$ROOT" "$@"
    ;;
  --update)
    if (( $# > 0 )) && [[ "${!#}" == "--allow-unverified-vm" ]]; then
      set -- "${@:1:$#-1}"
    fi
    if [[ $# -eq 0 ]]; then
      python3 -m installer.ops update "$ROOT"
    elif [[ $# -eq 1 ]]; then
      python3 -m installer.ops update "$(realpath -- "$1")"
    else
      usage
      exit 2
    fi
    ;;
  --rollback)
    python3 -m installer.ops rollback "$@"
    ;;
  --uninstall)
    python3 -m installer.ops uninstall "$@"
    ;;
  *)
    usage
    exit 2
    ;;
esac
