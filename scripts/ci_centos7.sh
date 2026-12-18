#!/usr/bin/env bash

# Run the checks inside a CentOS 7 container. The workspace is expected to be
# mounted read-only. Packages are installed as root, then the suite runs as an
# ordinary user with its own HOME, as on a real host.
#
# Required environment: SOURCE_SERVER_ARCHIVE, RUNTIME_DIR
# Optional environment: PREVIOUS_CLI with PREVIOUS_ARCHIVE for a cross-version
#   upgrade, REPAIR_CLI for a same-version repair, CENTOS_VAULT as the package
#   source base URL.

set -euo pipefail

ROOT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
: "${SOURCE_SERVER_ARCHIVE:?SOURCE_SERVER_ARCHIVE is required}"
: "${RUNTIME_DIR:?RUNTIME_DIR is required}"
PREVIOUS_ARCHIVE=${PREVIOUS_ARCHIVE:-}
PREVIOUS_CLI=${PREVIOUS_CLI:-}
REPAIR_CLI=${REPAIR_CLI:-}
CENTOS_VAULT=${CENTOS_VAULT:-http://vault.centos.org/7.9.2009}
readonly TEST_USER=zcode-test

[[ $(id -u) == 0 ]] || { echo "ci_centos7.sh must run as root in the container" >&2; exit 2; }
[[ -z "${PREVIOUS_CLI}" || -f "${PREVIOUS_ARCHIVE}" ]] || {
    echo "PREVIOUS_CLI requires PREVIOUS_ARCHIVE" >&2; exit 2; }

cat /etc/centos-release
printf 'Kernel: %s\n' "$(uname -r)"

# CentOS 7 is archived; mirrorlist.centos.org no longer resolves.
sed -i -e 's|^mirrorlist=|#mirrorlist=|g' \
    -e "s|^#baseurl=http://mirror.centos.org/centos/\$releasever|baseurl=${CENTOS_VAULT}|g" \
    -e "s|^#baseurl=http://mirror.centos.org/\$contentdir/\$releasever|baseurl=${CENTOS_VAULT}|g" \
    /etc/yum.repos.d/CentOS-*.repo
if ! yum install -y make python3 openssh-server openssh-clients binutils >/tmp/ci-centos7-yum.log 2>&1; then
    cat /tmp/ci-centos7-yum.log >&2
    exit 1
fi
id -u "${TEST_USER}" >/dev/null 2>&1 || useradd -m -s /bin/bash "${TEST_USER}"

as_test_user() { runuser -u "${TEST_USER}" -- env HOME="/home/${TEST_USER}" PATH="${PATH}" "$@"; }

as_test_user make -C "${ROOT_DIR}" lint
as_test_user make -C "${ROOT_DIR}" test

integration=(python3 "${ROOT_DIR}/tests/integration_source_server.py"
    --runtime-dir "${RUNTIME_DIR}" --archive "${SOURCE_SERVER_ARCHIVE}")
if [[ -n "${PREVIOUS_CLI}" ]]; then
    integration+=(--previous-cli "${PREVIOUS_CLI}" --previous-archive "${PREVIOUS_ARCHIVE}")
fi
if [[ -n "${REPAIR_CLI}" ]]; then
    integration+=(--repair-cli "${REPAIR_CLI}")
fi
as_test_user "${integration[@]}"
