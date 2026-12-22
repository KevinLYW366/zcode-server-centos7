# zcode-server-centos7

Run ZCode remote components on CentOS 7 with private runtime libraries. Each
release supports exactly one ZCode version, the one in its tag: release
`vX.Y.Z` supports **Windows x64 ZCode X.Y.Z** connecting over SSH to
**CentOS 7 x86-64**. No root access is required; the Windows client remains
unchanged. The bundle includes the private runtime.

## Requirements

- CentOS 7 x86-64, Linux kernel 3.10 or newer, with Bash as the SSH login shell.
- Python 3.6+, Bash 4+, GNU `tar`, `timeout`, `readelf`, `sha256sum`,
  `readlink`, `awk`, `sed`, `grep`, `sort`, and `mktemp`.
- `curl` for the downloads below, or transfer the files to the host.
- The default server root, `$HOME/.zcode`, for desktop connections.

Run the commands on the remote host as the user used for SSH connections,
and continue only after the previous command succeeds.

## Quick start

The steps below install the latest release. For another ZCode version, use
the [release](https://github.com/KevinLYW366/zcode-server-centos7/releases)
tagged with that version. Complete the remote installation before connecting
from Windows.

1. Download and verify the tool. The first command resolves the tag of the
   latest release. On CentOS 7, `curl` saves one file per `-O`, so the two
   downloads are separate commands:

   ```bash
   release=https://github.com/KevinLYW366/zcode-server-centos7/releases
   tag=$(curl -fsSLI -o /dev/null -w '%{url_effective}' "${release}/latest" | sed 's|.*/tag/||')
   bundle="zcode-server-centos7-${tag#v}-x86_64.tar.gz"
   curl -fLO "${release}/download/${tag}/${bundle}"
   curl -fLO "${release}/download/${tag}/${bundle}.sha256"
   sha256sum -c "${bundle}.sha256"
   tar -xzf "${bundle}"
   cd "zcode-server-centos7-${tag#v}"
   ```

2. Download the official Source Server archive pinned by this release, then
   install and verify:

   ```bash
   curl -fLO "$(python3 -c 'import json; print(json.load(open("compatibility.json"))["source_server"]["url"])')"
   bin/zcode-centos7 source-server install --archive "$PWD/zcode-server-linux-x64.tar.gz"
   bin/zcode-centos7 source-server verify
   bin/zcode-centos7 source-server status --json
   ```

   Installation checks the official size and SHA256 recorded in
   `compatibility.json`, installs the server, and enables the SSH hook.
   Connect only after verification succeeds and status reports `"ready": true`.

3. Open the ZCode desktop of the same version on Windows and connect over SSH
   with the same user.

## Upgrade and maintenance

Run these commands from the unpacked tool directory of the new release.

### Upgrade or repair

Finish remote tasks and disconnect the desktop. Keep the previous tool, the
official archive, and the installed recovery material; do not clean them up
during the upgrade. Download and unpack the new tool and its official
archive as shown above, then run:

```bash
bin/zcode-centos7 source-server repair --archive "$PWD/zcode-server-linux-x64.tar.gz"
bin/zcode-centos7 source-server verify
bin/zcode-centos7 source-server status --json
```

Reconnect from Windows only after verification succeeds and status reports
`"ready": true`. Replacing the tool files alone does not migrate the server
or its state; `repair` does. Stop on any failure and check recovery before
retrying. Supported upgrade sources and recovery procedures are in the
[upgrade guide](docs/UPGRADE_POLICY.md#7-user-deployment-and-recovery).

### Check status

```bash
bin/zcode-centos7 source-server status --json
bin/zcode-centos7 source-server verify
```

`verify --handshake` additionally starts or reuses a daemon and leaves it
running; ordinary `verify` starts none.

### Disable compatibility

```bash
bin/zcode-centos7 source-server uninstall
```

This removes the managed SSH hook from `.bashrc`, preserving unrelated
content and later edits. It retains the server, runtime, archives, and
backups, and does not stop server processes or roll back the server version.

## Limits

- Keep the desktop pinned to the ZCode version of the installed release, the
  one named by its tag. The SSH probe cannot identify the client version.
- Install and update through the remote helper. Desktop-managed updates run
  an unpatched bootstrap Node that cannot start with CentOS 7's system
  libraries.
- The managed `.bashrc` hook enables the private runtime only for the exact
  known SSH probe after integrity checks. Ordinary commands use the system
  environment; no global `LD_LIBRARY_PATH` or `LD_PRELOAD` is added.
- Releases are verified automatically: the SSH probe is extracted from the
  official desktop package, and the integration suite plus an upgrade from
  the previous release run in a CentOS 7 container. Operation inside the
  Windows desktop is not tested.
- Prepared archives contain host-specific absolute paths. Do not copy them to
  another installation root.
- Host reboot recovery has not been tested or guaranteed.

## Documentation

The version-specific facts of a release are in `compatibility.json`, the
release notes, and the validation record; the other documents apply to every
release.

- [Release notes](docs/RELEASE_NOTES.md)
- [Upgrade policy and recovery guide](docs/UPGRADE_POLICY.md)
- [Validation record of this release](docs/VALIDATION.md)
- [Runtime source and build instructions](docs/USING_VSCODE_RUNTIME.md)

Inspired by [vscode-server-centos7](https://github.com/MikeWang000000/vscode-server-centos7).
Project management code uses the [MIT License](LICENSE). Runtime components
retain their upstream licenses; see [third-party notices](THIRD_PARTY_NOTICES.md)
and the bundled `runtime/licenses/` directory.
