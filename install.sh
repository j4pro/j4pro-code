#!/usr/bin/env bash
# j4pro code installer for macOS and Linux.
#
#   curl -fsSL https://github.com/j4pro/j4pro-code/releases/latest/download/install.sh | bash
#
# Options (environment variables):
#   J4PRO_VERSION=v0.1.0       install a specific release instead of the latest
#   J4PRO_INSTALL_DIR=…        where the app folder goes      (default: ~/.j4pro/app)
#   J4PRO_BIN_DIR=…            where the `j4pro` link goes    (default: ~/.local/bin)
#   J4PRO_NO_MODIFY_PATH=1     don't add the bin folder to your shell profile
set -euo pipefail

REPO="${J4PRO_REPO:-j4pro/j4pro-code}"
VERSION="${J4PRO_VERSION:-latest}"
INSTALL_DIR="${J4PRO_INSTALL_DIR:-$HOME/.j4pro/app}"
BIN_DIR="${J4PRO_BIN_DIR:-$HOME/.local/bin}"

if [ -t 1 ]; then
  BLUE=$'\033[1;38;2;61;142;255m' RED=$'\033[1;38;2;255;59;78m' GREEN=$'\033[1;38;2;79;214;122m'
  DIM=$'\033[2m' BOLD=$'\033[1m' RESET=$'\033[0m'
else
  BLUE="" RED="" GREEN="" DIM="" BOLD="" RESET=""
fi

info() { printf '%s[*]%s %s\n' "$BLUE" "$RESET" "$1"; }
ok() { printf '%s[+]%s %s\n' "$GREEN" "$RESET" "$1"; }
fail() { printf '%s[-]%s %s\n' "$RED" "$RESET" "$1" >&2; exit 1; }

download() {  # url, destination, [progress]
  if command -v curl >/dev/null 2>&1; then
    if [ -n "${3:-}" ] && [ -t 2 ]; then  # a progress bar for the big archive
      curl -fL --retry 3 --progress-bar -o "$2" "$1"
    else
      curl -fsSL --retry 3 -o "$2" "$1"
    fi
  elif command -v wget >/dev/null 2>&1; then
    if [ -n "${3:-}" ] && [ -t 2 ]; then wget -q --show-progress -O "$2" "$1"; else wget -q -O "$2" "$1"; fi
  else
    fail "curl or wget is required"
  fi
}

sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  else shasum -a 256 "$1" | cut -d' ' -f1
  fi
}

# ---------------------------------------------------------------- platform
case "$(uname -s)" in
  Darwin) os="macos" ;;
  Linux) os="linux" ;;
  MINGW* | MSYS* | CYGWIN*) fail "on Windows, run in PowerShell: irm https://github.com/$REPO/releases/latest/download/install.ps1 | iex" ;;
  *) fail "unsupported system: $(uname -s)" ;;
esac
case "$(uname -m)" in
  x86_64 | amd64) arch="x64" ;;
  arm64 | aarch64) arch="arm64" ;;
  *) fail "unsupported CPU: $(uname -m)" ;;
esac
# a shell running under Rosetta reports x64 on Apple silicon: prefer the native build
if [ "$os" = "macos" ] && [ "$arch" = "x64" ] && [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = "1" ]; then
  arch="arm64"
fi
asset="j4pro-$os-$arch.tar.gz"

if [ -n "${J4PRO_DOWNLOAD_BASE:-}" ]; then  # a mirror, or a local folder served over http for testing
  base="$J4PRO_DOWNLOAD_BASE"
elif [ "$VERSION" = "latest" ]; then
  base="https://github.com/$REPO/releases/latest/download"
else
  base="https://github.com/$REPO/releases/download/$VERSION"
fi

printf '\n%s┌──(%sj4pro%s㉿%sinstall%s)-[%s%s-%s%s]%s\n' "$BLUE" "$RED" "$BLUE" "$RESET$BOLD" "$BLUE" "$RESET" "$os" "$arch" "$BLUE" "$RESET"

# ---------------------------------------------------------------- download
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

info "Downloading $asset ($VERSION, about 85 MB: Python and every provider are bundled)"
download "$base/$asset" "$tmp/$asset" progress || fail "download failed: $base/$asset"
download "$base/$asset.sha256" "$tmp/$asset.sha256" || fail "checksum download failed"

expected="$(cut -d' ' -f1 <"$tmp/$asset.sha256")"
actual="$(sha256 "$tmp/$asset")"
[ "$expected" = "$actual" ] || fail "checksum mismatch (expected $expected, got $actual)"
ok "Checksum verified"

# ---------------------------------------------------------------- install
info "Installing to $INSTALL_DIR"
tar -xzf "$tmp/$asset" -C "$tmp"
mkdir -p "$INSTALL_DIR" "$BIN_DIR"
rm -rf "$INSTALL_DIR/j4pro.old"
[ -d "$INSTALL_DIR/j4pro" ] && mv "$INSTALL_DIR/j4pro" "$INSTALL_DIR/j4pro.old"
mv "$tmp/j4pro" "$INSTALL_DIR/j4pro"
rm -rf "$INSTALL_DIR/j4pro.old"
[ "$os" = "macos" ] && xattr -dr com.apple.quarantine "$INSTALL_DIR/j4pro" 2>/dev/null || true
ln -sf "$INSTALL_DIR/j4pro/j4pro" "$BIN_DIR/j4pro"
ok "Installed $("$BIN_DIR/j4pro" --version 2>/dev/null || echo j4pro)"

# ---------------------------------------------------------------- PATH
case ":$PATH:" in
  *":$BIN_DIR:"*) on_path=1 ;;
  *) on_path=0 ;;
esac
if [ "$on_path" = 0 ] && [ "${J4PRO_NO_MODIFY_PATH:-0}" != "1" ]; then
  case "$(basename "${SHELL:-sh}")" in
    zsh) profile="$HOME/.zshrc"; line="export PATH=\"$BIN_DIR:\$PATH\"" ;;
    bash) profile="$HOME/.bashrc"; [ "$os" = "macos" ] && profile="$HOME/.bash_profile"; line="export PATH=\"$BIN_DIR:\$PATH\"" ;;
    fish) profile="$HOME/.config/fish/config.fish"; line="fish_add_path \"$BIN_DIR\"" ;;
    *) profile="$HOME/.profile"; line="export PATH=\"$BIN_DIR:\$PATH\"" ;;
  esac
  mkdir -p "$(dirname "$profile")"
  if ! grep -qsF "$BIN_DIR" "$profile"; then
    printf '\n# j4pro code\n%s\n' "$line" >>"$profile"
    ok "Added $BIN_DIR to PATH in $profile"
  fi
  printf '%s    open a new terminal, or run: %s%s\n' "$DIM" "$line" "$RESET"
fi

printf '\n%s└─$%s %sj4pro%s  %sto start in any project folder%s\n\n' "$BLUE" "$RESET" "$BOLD" "$RESET" "$DIM" "$RESET"
