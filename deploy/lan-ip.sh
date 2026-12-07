#!/usr/bin/env bash
# Print this machine's primary private IPv4 on the active Wi-Fi/Ethernet interface, for LAN
# dev mode (deploy/compose.lan.yml). With --write, also set DEV_LAN_HOST=<ip> in deploy/.env
# (only that line is replaced, or appended if missing).
#
#   deploy/lan-ip.sh            # print the IP
#   deploy/lan-ip.sh --write    # print it and update deploy/.env
#
# Linux and macOS natively. On Windows (Git Bash, WSL) it asks deploy/lan-ip.ps1, because
# WSL / Docker only see their own virtual network.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
env_file="${ENV_FILE:-$here/.env}"
write=0
case "${1:-}" in
  --write) write=1 ;;
  "") ;;
  *) echo "usage: $0 [--write]" >&2; exit 2 ;;
esac

virtual_re='^(lo|docker|br-|veth|virbr|vboxnet|vmnet|tun|tap|wg|tailscale|zt|utun|ppp|ipsec|bridge|awdl|llw|CloudflareWARP)'

is_private() {
  local a b
  IFS=. read -r a b _ _ <<<"$1"
  [[ $a == 10 ]] || [[ $a == 192 && $b == 168 ]] || [[ $a == 172 && $b -ge 16 && $b -le 31 ]]
}

find_ip() {
  local kernel ip="" dev=""
  kernel="$(uname -s)"
  if [[ $kernel == MINGW* || $kernel == MSYS* || $kernel == CYGWIN* ]] \
     || grep -qi microsoft /proc/version 2>/dev/null; then
    local ps1="$here/lan-ip.ps1"
    command -v wslpath >/dev/null 2>&1 && grep -qi microsoft /proc/version 2>/dev/null && ps1="$(wslpath -w "$ps1")"
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$ps1" | tr -d '\r'
    return
  fi
  if [[ $kernel == Darwin ]]; then
    dev="$(route -n get default 2>/dev/null | awk '/interface:/ {print $2}')"
    [[ -n $dev ]] && ip="$(ipconfig getifaddr "$dev" 2>/dev/null || true)"
  else
    # Interfaces with a default route, lowest metric first.
    while read -r dev; do
      [[ $dev =~ $virtual_re ]] && continue
      ip="$(ip -4 -o addr show dev "$dev" scope global 2>/dev/null | awk '{split($4,a,"/"); print a[1]; exit}')"
      [[ -n $ip ]] && is_private "$ip" && break
      ip=""
    done < <(ip -4 route show default 2>/dev/null \
               | awk '{m=0; for(i=1;i<=NF;i++){if($i=="dev")d=$(i+1); if($i=="metric")m=$(i+1)} print m, d}' \
               | sort -n | awk '{print $2}')
  fi
  if [[ -z $ip || $dev =~ $virtual_re ]] || ! is_private "$ip"; then
    echo "No private IPv4 found on a connected Wi-Fi/Ethernet interface." >&2
    return 1
  fi
  echo "Using interface '$dev'" >&2
  echo "$ip"
}

ip="$(find_ip)"
[[ -n $ip ]] || exit 1
echo "$ip"

if (( write )); then
  line="DEV_LAN_HOST=$ip"
  if [[ -f $env_file ]]; then
    tmp="$(mktemp)"
    # Other lines are kept verbatim (CRLF files are normalised to LF, which compose accepts).
    awk -v line="$line" '
      { sub(/\r$/, "") }
      /^[[:space:]]*DEV_LAN_HOST[[:space:]]*=/ { print line; found = 1; next }
      { print }
      END { if (!found) print line }
    ' "$env_file" > "$tmp"
    cat "$tmp" > "$env_file"
    rm -f "$tmp"
  else
    printf '%s\n' "$line" > "$env_file"
    echo "Created $env_file; copy the rest from deploy/.env.example (MySQL passwords)." >&2
  fi
  echo "Wrote $line to $env_file" >&2
fi
