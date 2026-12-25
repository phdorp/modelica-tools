#!/usr/bin/env bash
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive

# Pin OpenModelica: the "stable" channel ships pre-releases, so use "release"
# and an exact version. Bump deliberately and run the full test suite.
# The rolling apt repository keeps only the newest release, so install from the
# archive of the pinned one.
OMC_VERSION="1.27.2-1"
OMC_REPOSITORY="https://build.openmodelica.org/omc/builds/linux/releases/${OMC_VERSION%-*}"

if [ "$(id -u)" -ne 0 ]; then
  SUDO="sudo"
else
  SUDO=""
fi

$SUDO apt-get update
$SUDO apt-get install -y --no-install-recommends ca-certificates curl gnupg pipx
curl -fsSL https://build.openmodelica.org/apt/openmodelica.asc | gpg --dearmor | $SUDO tee /usr/share/keyrings/openmodelica-keyring.gpg >/dev/null
CODENAME="$(grep -E '(UBUNTU|DEBIAN|VERSION)_CODENAME' /etc/os-release | sort | cut -d= -f2 | head -1)"
echo "deb [arch=amd64 signed-by=/usr/share/keyrings/openmodelica-keyring.gpg] ${OMC_REPOSITORY} ${CODENAME} release" | $SUDO tee /etc/apt/sources.list.d/openmodelica.list >/dev/null
$SUDO apt-get update
$SUDO apt-get install -y --no-install-recommends \
  "omc=${OMC_VERSION}" "omlibrary=${OMC_VERSION}" "libomccpp=${OMC_VERSION}" clang libomp-dev
$SUDO rm -rf /var/lib/apt/lists/*
