#!/usr/bin/env bash
set -euo pipefail
lite_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
case "$(uname -m)" in
  aarch64|arm64) lite_executable="$lite_dir/UBUNTU_ARM64" ;;
  x86_64) lite_executable="$lite_dir/UBUNTU" ;;
  *) printf '%s\n' 'Lite supports Ubuntu x64/ARM64 and Windows x64.' >&2; exit 1 ;;
esac
if [[ ! -x "$lite_executable" ]]; then
  if ! command -v cargo >/dev/null 2>&1; then
    printf '%s\n' 'Build Lite with Rust first: python3 LITE-MODE/tools/build.py' >&2
    exit 1
  fi
  cargo build --locked --release -j 4 --manifest-path "$lite_dir/Cargo.toml"
  cp -- "$lite_dir/target/release/mcu-flasher-lite" "$lite_executable"
  chmod +x -- "$lite_executable"
fi
# An account that joined dialout (Arch: uucp) after this desktop session started gets the group
# now, as MCU Flasher does, so USB ports open without signing out. sg asks a listed member for no
# password; if it would ask, or does not give the group, Lite starts as before.
if [[ "$(uname -s)" == Linux && -z "${MCU_FLASHER_SERIAL_GROUP:-}" ]] && command -v sg >/dev/null 2>&1; then
  account="$(id -un 2>/dev/null)" || true
  for group in dialout uucp; do
    gid="$(getent group "$group" 2>/dev/null | cut -d: -f3)" || true  # A missing group is no error.
    [[ -n "$gid" ]] || continue
    if [[ " $(id -G "$account") " == *" $gid "* && " $(id -G) " != *" $gid "* \
          && " $(sg "$group" -c 'id -G' </dev/null 2>/dev/null) " == *" $gid "* ]]; then
      export MCU_FLASHER_SERIAL_GROUP="$group"
      umask "$(printf '%04o' "$(( 8#$(umask) | 8#022 ))")"  # New files stay unwritable by the group.
      exec sg "$group" -c "exec $(printf '%q ' "$lite_executable" "$@")"
    fi
  done
fi
exec "$lite_executable" "$@"
