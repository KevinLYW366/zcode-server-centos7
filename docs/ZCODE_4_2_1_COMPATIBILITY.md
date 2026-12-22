# ZCode 4.2.1 compatibility

Investigation date: 2026-12-15. Candidate tool version: 0.2.9-rc.1.
This is a routine adaptation of the 0.2.8 workflow for the new ZCode
4.2.1 release under the
[versioning policy](UPGRADE_POLICY.md#6-versioning-and-release).

## Failure and scope

The Windows desktop reports that ZCode 4.2.1 is available. As with the
earlier update history, a client update raises the minimum compatible
server version, so the desktop must not be updated until the CentOS 7
server side is adapted and repaired. The existing installed 4.2.0
compatible release keeps working with the pinned 4.2.0 client.

The official 4.2.1 Source Server archive keeps the same bootstrap
structure as 4.2.0: `bin/zcode` is a POSIX shell script that executes
`runtime/node` with `runtime/server-cli.js`, and it is byte-identical
to 4.2.0. The 4.2.1 server CLI and core declare
`ZCODE_MIN_COMPATIBLE_VERSION = "4.2.1"`, where 4.2.0 declared
`"4.2.0"`; a mixed client/server pair is therefore not a supported end
state and both sides must move together. The release does not change
the installation model, state format, or command contract.

## Pinned inputs

- [Official release descriptor](https://cdn-zcode.z.ai/zcode/electron/releases/4.2.1/source-server-release.json).
- [Official Linux x64 archive](https://cdn-zcode.z.ai/zcode/electron/releases/4.2.1/zcode-server-linux-x64.tar.gz).
- Size: 97,769,829 bytes.
- SHA-256: `90677883f1b053924541d9fde6ccb9d544f11b8a5f07b8c7570d232a10ba2eb2`.
- Runtime identity: `vscode-1.137.0-glibc-2.44-libstdcxx-6.0.36-x86_64`.

The downloaded size and SHA-256 match the official descriptor. A full
file-by-file comparison with the verified 4.2.0 archive found:

- All 13 ELF files of 4.2.0 are byte-identical to their 4.2.1
  counterparts, including Node, bfs, ugrep, ripgrep, and every native
  module (`koffi`, `node-pty`, `unsafe-pointer`, `opentui-core`,
  `@napi-rs/keyring-linux-x64-gnu`). No ELF file was added or removed.
- The three exact patch targets (`runtime/node`,
  `runtime/tools/bfs/bfs`, `runtime/tools/ugrep/ugrep`) are
  byte-identical, so the pinned executable hashes in
  [compatibility.json](../compatibility.json) are unchanged.
- `bin/zcode` is byte-identical; the startup chain is unchanged.
- The new manifest reports appVersion 4.2.1, nodeVersion 22.16.0, and
  target linux-x64. Entry points, the native module list (`node-pty`),
  the search tool list, the plugin list, and the five component
  identifiers and paths keep the 4.2.0 shape; only component hashes
  changed, which the component identity logic recomputes anyway.
- The file-set delta is minimal and JavaScript-level only. Compared
  with 4.2.0, 4.2.1 adds six files and removes nothing: the
  `set-workflow-auto-resume` tool contract (dist declarations, map,
  bundle, and TypeScript source), the
  `workflow-runs-quota-resume.ts` protocol source under
  `@zcode/shared`, and one contracts test. 56 tracked files changed in
  place: TypeScript sources, declarations, and bundled dist assets
  under `@zcode/contracts` and `@zcode/shared`, five `zcode-cua-plugin`
  assets, `server-cli.js`, `server-core.js`, `zcode.cjs`, and the
  manifest. The feature delta is the workflow quota auto-resume
  capability plus matching protocol and tool contract updates. None of
  it affects the ELF layer, the patch targets, or the startup chain.

The existing private runtime and the exact patch targets therefore
remain suitable without modification. Node, bfs, and ugrep keep
receiving private interpreters in a derived archive; JavaScript and
other binaries remain unchanged.

Behavioral checks against the extracted 4.2.1 tree confirm the 4.2.0
mechanisms carry over unchanged: `--prepare-credentials` exists on the
server CLI update/serve forms, the core still requires the private
`credential-secret` state, the downgrade guard
(`source-server-downgrade-unconfirmed` with `--allow-downgrade`) is
present, the node-pty entry file
`runtime/node_modules/node-pty/lib/index.js` still has the same
`exports`-without-`main` package shape, and the Node version stays
`v22.16.0`. The option markers used by the helper (`--from-archive`,
`--prepare-credentials`, `--server-root`, `--allow-downgrade`,
`--daemon`, `--json`) occur with identical counts in the 4.2.0 and
4.2.1 server CLI.

The retained probe fixture is still `src/probe-3.16.2.sh`. The Windows
4.2.1 Host bundle has not been independently inspected, and the probe
template is not embedded in the server archive (confirmed for 3.16.3,
3.17.1, 3.17.2, 3.18.2, 3.19.1, 4.0.0, 4.1.2, 4.2.0, and 4.2.1), so the
4.2.1 client probe text cannot be verified from the server side before
connection. The unchanged bootstrap and ELF layer make a probe change
unlikely; if the 4.2.1 client sends a different command, the managed
hook safely falls back to system behavior and the connection fails
without environment overrides, requiring a new captured fixture.

## Adaptation

No server-side behavior change required adaptation in
`src/source_server.py`. The 3.18.2 adaptations — `--prepare-credentials`
on the forward update activation and the opt-in verify daemon start, the
keyring prebuild in the native-module load checks, and the rollback that
appends `--allow-downgrade` for retained releases of 3.17.1 or newer —
apply unchanged to 4.2.1. The adaptation is limited to pinned
identities in `compatibility.json`, the tool version, tests, and
documentation.

## Validation

The following automated checks passed on CentOS 7, kernel
`3.10.0-1160.el7.x86_64`, on 2026-12-15:

- Syntax checks, CLI regressions, all 14 Python unit tests, and ShellCheck
  0.11.0. CLI, compatibility metadata, and candidate versions agree.
- Fresh-install integration with the official 4.2.1 archive: preparation
  without activation, repeat installation, native modules and PTY (including
  the keyring prebuild), search tools, immutable release integrity,
  exact retained SSH probe and wrapper, corruption fallback, daemon
  handshake with prepared credential storage, activation-fault rollback,
  incomplete recovery followed by explicit repair, crash/stale-state
  recovery, daemon survival after SSH disconnect, and profile-preserving
  uninstall.
- Cross-version upgrade using the unmodified packaged public 0.2.8 helper
  and official 4.2.0 archive as the upgrade source: a disposable 4.2.0
  daemon was started, 4.2.1 was prepared without changing the active
  pointer, an injected failure after real 4.2.1 activation restored the
  old archive identity, compatibility state, and hook, and the old helper
  verified daemon readiness in the rolled-back state. The subsequent real
  upgrade succeeded.
- The complete suite was rerun with the built local 0.2.9-rc.1 bundle as
  the new helper, including the cross-version upgrade path.
- The release bundle's archive and standalone compatibility metadata
  passed SHA256 verification.

All installations and loopback SSH sessions used temporary HOME directories
under `/tmp`. The production `.bashrc`, server current pointer, and
compatibility state were not touched; no production upgrade or host reboot
was performed.

## Desktop acceptance and stable promotion (2026-12-15)

The user repaired the real default `~/.zcode` installation with the local
0.2.9-rc.1 helper and the official 4.2.1 archive from a plain SSH session
with the desktop disconnected. The compatibility state was refreshed to
tool 0.2.9-rc.1 / ZCode 4.2.1, the 4.2.1 release became active,
`verify` passed, and status reported `"ready": true`. The user then updated
the Windows desktop to ZCode 4.2.1, reconnected, and confirmed completion
of the agreed desktop acceptance scope: SSH connection and reconnection,
remote project access, file creation, reading, and editing, terminal
commands, filename and content searches, Git status, and a short
observable task with disconnect/reconnect persistence. The managed hook
therefore still receives an acceptable probe command from the 4.2.1
client; the probe fixture remains the retained exact 3.16.2 text. The
production derived archive SHA-256 for this host/root is
`2d2c66ffd3eb7d7c41e8855e1f12065862d1aa153d1635cf615429377f1f8011`;
it is specific to that installation, not a distributable identity.
Host reboot was not performed or claimed.

After desktop acceptance, the candidate was promoted to stable
**0.2.9**: `end_to_end_verified_zcode_versions` now includes 4.2.1, the
desktop validation entries record the user confirmation, and the pending
list is empty. Local 0.2.9-rc.1 installations require one `repair` with
the stable 0.2.9 helper to refresh the versioned state and support files;
this keeps Server 4.2.1 and is not a downgrade. Automated suites do not
rerun desktop acceptance; that evidence remains the user-confirmed
2026-12-15 result above.

## Probe correction (2026-12-18)

The paragraphs above that call a probe change "unlikely" and conclude that
the managed hook "still receives an acceptable probe command from the 4.2.1
client" were inferences from the unchanged bootstrap, not observations. They
are withdrawn.

- The retained fixture `src/probe-3.16.2.sh` was the exact command built by
  the 3.16.2 desktop, and the official 3.16.2 Linux package reproduces it byte
  for byte. The 4.2.1 desktop builds a different command of 1682 characters,
  so the hook did not match the 4.2.1 client during the acceptance above, and
  the probe ran with the system environment.
- Connections nevertheless worked, because the 4.2.1 client only warns about a
  glibc older than 2.28 (`warnUnsupportedLibc`) where 3.16.2 rejected it
  (`assertSupportedGlibc`). The acceptance therefore does not show that the
  private runtime took effect for the 4.2.1 probe.
- The fixture is now `src/ssh_probe.sh`: the exact 4.2.1 command (1682
  characters, SHA-256
  `55e3c6965316d7ad564f984ad44c0b2fa89bc1026d2c1182d4bd6d6d38d6ead1`), extracted
  statically from `buildSourceServerProbeCommand` in `resources/app.asar` of the
  official Linux x64 rpm (package SHA-256
  `339bbc605ab1df57e24a5b587f6641b30437f3391e522a6653f6a6dd0578bb2a`, `app.asar`
  SHA-256 `5ae3abb7502a88167e80238a0fe61d698c56089de2cceb39f580391d7b8a29a4`).
  The production artifact policy sends the probe without a `RELEASE` section,
  which is the only form the fixture needs. The Windows 4.2.1 installer
  (SHA-256 `8278b01ca8a12abf2592d2680ff19870dfa0c0e2c39a8e3d94e1ba8c9882b0d8`)
  could not be unpacked here and has not been inspected; at 3.16.2 the Windows
  and Linux Host bundles were identical.
- With the corrected fixture, the integration suite passed on a real CentOS 7
  host (kernel 3.10.0-1160.el7.x86_64) and in a `centos:7` container on the
  same kernel, including an upgrade from tool 0.2.8 and a same-version repair
  from tool 0.2.9. Windows desktop acceptance was not repeated; it is no longer
  part of the release gate. See `compatibility.json` for the evidence.

## Maintenance release 0.2.10 (2026-12-21)

Generated by the release automation. The official 4.2.1 server archive and the pinned runtime are unchanged. The probe fixture is the exact command built by buildSourceServerProbeCommand in the desktop Host bundle, extracted statically from the official ZCode 4.2.1 Windows x64 installer (package SHA-256 8278b01ca8a12abf2592d2680ff19870dfa0c0e2c39a8e3d94e1ba8c9882b0d8, app.asar SHA-256 38617e26ec69dc92c448d32209fc02cd29e09718b173f9aabf09885059335aa4) and the Linux x64 rpm (package SHA-256 339bbc605ab1df57e24a5b587f6641b30437f3391e522a6653f6a6dd0578bb2a), which build the same command. It is identical to the previous fixture (1682 characters). The client warns about a glibc older than 2.28.

Automated checks passed on 2026-12-21. They ran on the runner and, except for ShellCheck, again in a centos:7 container on kernel `7.0.0-1024-azure` (GitHub-hosted Linux 20261214.36.1):

- Syntax checks, CLI regressions, all the Python unit tests and ShellCheck.
- Fresh-install integration with the official 4.2.1 archive: preparation without activation, repeated installation, native modules and PTY, search tools, immutable release integrity, the exact SSH probe and wrapper, corruption fallback, daemon handshake with prepared credential storage, activation-fault rollback, incomplete recovery followed by explicit repair, crash and stale-state recovery, and profile-preserving uninstall.
- A same-version repair from tool 0.2.9 refreshed the versioned state and support files in place.

The release bundle is built from the merged commit by the release workflow. Windows desktop acceptance was not part of the release gate; the user confirmed it afterwards (next section). Host reboot recovery is not tested.

## Desktop acceptance of tool 0.2.10 (2026-12-22)

The user repaired the real default `~/.zcode` installation from tool 0.2.9
with the published 0.2.10 bundle and the official 4.2.1 archive on 2026-12-22.
The compatibility state records tool 0.2.10 / ZCode 4.2.1, `status --json`
reports `"ready": true`, and the managed hook and support files now deploy the
4.2.1 probe fixture (SHA-256
`55e3c6965316d7ad564f984ad44c0b2fa89bc1026d2c1182d4bd6d6d38d6ead1`). The user
then ran the desktop acceptance procedure from the Windows ZCode 4.2.1 desktop
and reported it as passed. The procedure covered the connection log, SSH
connection and reconnection, remote project access, file creation, reading,
and editing, terminal commands, filename and content searches, Git status,
and a short observable task with disconnect/reconnect persistence. Its key
check was that the client's warning about a glibc older than 2.28 no longer
appears when it connects.

This is a user confirmation recorded after the release:
`compatibility.json` holds it as `desktop_acceptance` with status
`user-confirmed`. Desktop acceptance remains outside the automated release
gate, and a new tool version starts from `not-performed`. Host reboot was not
performed or claimed.
