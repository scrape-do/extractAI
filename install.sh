#!/usr/bin/env bash
# extractAI installer for Linux and macOS.
#
#   curl -fsSL https://aiwebscraping.com/install.sh | bash
#
# It asks a few questions (page types, processor, how pages are opened) and downloads what you chose.
# To answer them up front, for scripts and AI agents:
#
#   curl -fsSL https://aiwebscraping.com/install.sh | bash -s -- --yes --types product,article
#
# Everything goes into one folder, ~/.extractai (EXTRACTAI_HOME moves it): its own Python, the program and the models.
# Only two things live elsewhere: the link ~/.local/bin/extractai and, when that folder is not on your PATH, one line in
# your shell's start file. No sudo. Remove it all with: extractai uninstall
set -euo pipefail

VERSION="1.0.0"
WHEEL_SHA256="e48d7c4291d927cfe216b77f155f1bd00610072d75409c506eb60dab8aa0b842"
WHEEL_URL="https://github.com/scrape-do/extractAI/releases/download/v$VERSION/extractai-$VERSION-py3-none-any.whl"
UV_VERSION="0.14.0"

say()  { printf '%s\n' "$*"; }
fail() { printf '\nextractAI was not installed: %s\n' "$1" >&2; [ $# -lt 2 ] || printf '%s\n' "$2" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

download() {   # url, file
  if have curl; then curl -fsSL --retry 3 --connect-timeout 20 -o "$2" "$1"
  else wget -q --tries=3 --timeout=20 -O "$2" "$1"; fi || fail "$1 could not be downloaded." "Check your connection and run the command again."
}

check() {      # file, sha256
  local got
  if have sha256sum; then got=$(sha256sum "$1" | cut -d' ' -f1); else got=$(shasum -a 256 "$1" | cut -d' ' -f1); fi
  [ "$got" = "$2" ] || fail "the download of ${1##*/} is damaged (its checksum does not match)." "Run the command again."
}

how_to_install() {   # package names -> the command for this system
  local sudo=""; [ "$(id -u)" = 0 ] || sudo="sudo "
  if have apt-get; then printf '%sapt-get update && %sapt-get install -y %s' "$sudo" "$sudo" "$*"
  elif have dnf; then printf '%sdnf install -y %s' "$sudo" "$*"
  elif have microdnf; then printf '%smicrodnf install -y %s' "$sudo" "$*"
  elif have zypper; then printf '%szypper install %s' "$sudo" "$*"
  elif have pacman; then printf '%spacman -S %s' "$sudo" "$*"
  else printf 'use the package manager of your system for %s' "$*"; fi
}

platform() {   # sets TARGET and UV_SHA256
  case "$(uname -s) $(uname -m)" in
    "Linux x86_64")          TARGET=x86_64-unknown-linux-gnu;  UV_SHA256=5ef099434875a9c9178db4c6d058b829f9b0619aaf9258ee38dec848acc216b9 ;;
    "Linux aarch64"|"Linux arm64") TARGET=aarch64-unknown-linux-gnu; UV_SHA256=8c02faed8eca1fba99194a9ee56c4795ff78d894bb28559cc2898257d7a88fef ;;
    "Darwin arm64")          TARGET=aarch64-apple-darwin;      UV_SHA256=9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1 ;;
    "Darwin x86_64")         fail "Macs with an Intel processor are not supported by PyTorch any more." "Use the Docker image instead: https://github.com/scrape-do/extractAI/blob/main/docs/docker.md" ;;
    MINGW*|MSYS*|CYGWIN*)    fail "this is Windows." 'Open PowerShell and run: irm https://aiwebscraping.com/install.ps1 | iex' ;;
    *)                       fail "$(uname -s) on $(uname -m) is not supported." "Use the Docker image instead: https://github.com/scrape-do/extractAI/blob/main/docs/docker.md" ;;
  esac
  if [ "$(uname -s)" = Linux ] && { ls /lib/ld-musl-* >/dev/null 2>&1; }; then
    fail "PyTorch does not support Alpine Linux." "Use the Docker image instead: https://github.com/scrape-do/extractAI/blob/main/docs/docker.md"
  fi
}

on_path() {    # makes `extractai` findable in new terminals
  case ":$PATH:" in *":$HOME/.local/bin:"*) return ;; esac
  local file line='export PATH="$HOME/.local/bin:$PATH"'
  case "${SHELL##*/}" in
    zsh)  file="$HOME/.zshrc" ;;
    bash) if [ "$(uname -s)" = Darwin ]; then file="$HOME/.bash_profile"; else file="$HOME/.bashrc"; fi ;;
    fish) file="$HOME/.config/fish/config.fish"; line='fish_add_path "$HOME/.local/bin"'; mkdir -p "${file%/*}" ;;
    *)    file="$HOME/.profile" ;;
  esac
  if ! grep -qsF "$line" "$file"; then printf '\n# extractAI\n%s\n' "$line" >> "$file"; fi
  say ""
  say "Open a new terminal to use the extractai command, or run this in the current one:"
  say "  $line"
}

main() {
  have curl || have wget || fail "curl is needed." "Install it first: $(how_to_install curl ca-certificates)"
  have tar || fail "tar is needed." "Install it first: $(how_to_install tar gzip)"
  platform
  local home="${EXTRACTAI_HOME:-$HOME/.extractai}" wheel new=1
  mkdir -p "$home/bin" || fail "$home cannot be created."
  home=$(cd "$home" && pwd)
  [ -f "$home/install.json" ] && new=0
  TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
  export UV_CACHE_DIR="$home/cache" UV_PYTHON_INSTALL_DIR="$home/python" UV_NO_CONFIG=1 UV_PYTHON_PREFERENCE=only-managed
  export EXTRACTAI_HOME="$home"

  if [ $new = 1 ]; then say "Installing extractAI $VERSION into $home"; else say "Updating extractAI in $home (models and settings stay)"; fi
  if [ "$("$home/bin/uv" --version 2>/dev/null | cut -d' ' -f2)" != "$UV_VERSION" ]; then
    download "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$TARGET.tar.gz" "$TMP/uv.tar.gz"
    check "$TMP/uv.tar.gz" "$UV_SHA256"
    tar -xzf "$TMP/uv.tar.gz" -C "$TMP"
    mv -f "$TMP/uv-$TARGET/uv" "$home/bin/uv"
  fi
  if [ ! -x "$home/venv/bin/python" ]; then
    "$home/bin/uv" venv --quiet --python 3.13 "$home/venv" || fail "its own Python could not be installed." "The lines above say why."
  fi

  if [ -n "${EXTRACTAI_WHEEL:-}" ]; then     # for testing a build before it is released
    wheel="$EXTRACTAI_WHEEL"
  else
    wheel="$TMP/${WHEEL_URL##*/}"
    download "$WHEEL_URL" "$wheel"
    check "$wheel" "$WHEEL_SHA256"
  fi
  "$home/bin/uv" pip install --quiet --python "$home/venv/bin/python" --no-deps --reinstall "$wheel" || fail "the program could not be installed." "The lines above say why."
  printf '{"version": "%s", "installed": "%s"}\n' "$VERSION" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$home/install.json"
  mkdir -p "$HOME/.local/bin"
  ln -sf "$home/venv/bin/extractai" "$HOME/.local/bin/extractai"

  # `curl ... | bash` feeds this script through standard input, so the questions read the keyboard directly
  local code=0
  case " $* " in
    *" --yes "*) "$home/venv/bin/extractai" setup "$@" || code=$? ;;
    *) if { true < /dev/tty; } 2>/dev/null; then "$home/venv/bin/extractai" setup "$@" < /dev/tty || code=$?
       else say ""; say "The program is installed. This is not a terminal, so nothing was asked. To finish:"; say "  extractai setup --yes --types product"; fi ;;
  esac
  on_path
  return $code
}

main "$@"   # last line on purpose: a script that arrives cut off does nothing
