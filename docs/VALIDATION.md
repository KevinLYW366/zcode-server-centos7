# ZCode 4.2.1 validation record

Investigation date: 2026-12-15. Record of release v4.2.1; written by hand for
the first release under the current scheme and completed by the release
automation.

## Scope

The Windows desktop reports that ZCode 4.2.1 is available. As with the
earlier update history, a client update raises the minimum compatible
server version, so the desktop must not be updated until the CentOS 7
server side is adapted and repaired. The official 4.2.1 Source Server
archive keeps the bootstrap structure of 4.2.0: `bin/zcode` is a POSIX
shell script that executes `runtime/node` with `runtime/server-cli.js`,
and it is byte-identical to 4.2.0. The 4.2.1 server CLI and core declare
`ZCODE_MIN_COMPATIBLE_VERSION = "4.2.1"`, where 4.2.0 declared `"4.2.0"`;
a mixed client/server pair is therefore not a supported end state. The
release does not change the installation model, state format, or command
contract.

## Pinned inputs

- [Official release descriptor](https://cdn-zcode.z.ai/zcode/electron/releases/4.2.1/source-server-release.json).
- [Official Linux x64 archive](https://cdn-zcode.z.ai/zcode/electron/releases/4.2.1/zcode-server-linux-x64.tar.gz).
- Size: 97,769,829 bytes.
- SHA-256: `90677883f1b053924541d9fde6ccb9d544f11b8a5f07b8c7570d232a10ba2eb2`.
- Runtime identity: `vscode-1.137.0-glibc-2.44-libstdcxx-6.0.36-x86_64` (unchanged).

A file-by-file comparison with the official 4.2.0 archive found:

- All 13 ELF files of 4.2.0 are byte-identical to their 4.2.1
  counterparts, including Node, bfs, ugrep, ripgrep, and every native
  module. No ELF file was added or removed, so the pinned executable
  hashes in [compatibility.json](../compatibility.json) are unchanged.
- `bin/zcode` is byte-identical; the startup chain is unchanged.
- `manifest.json` reports appVersion 4.2.1, nodeVersion 22.16.0, and
  target linux-x64, with the component, entry point, native, search tool
  and plugin shape of 4.2.0.
- Files: 6 added, 0 removed, 56 changed in place; none of them is an ELF
  file.
- The option markers used by the helper occur with the same counts as in
  4.2.0, and node-pty keeps the exports-without-main package shape.

## Client SSH probe

The probe fixture `src/ssh_probe.sh` is the exact command built by
`buildSourceServerProbeCommand` in the desktop Host bundle, extracted
staticly from the official ZCode 4.2.1 Windows x64 installer (package
SHA-256
`8278b01ca8a12abf2592d2680ff19870dfa0c0e2c39a8e3d94e1ba8c9882b0d8`,
app.asar SHA-256
`38617e26ec69dc92c448d32209fc02cd29e09718b173f9aabf09885059335aa4`) and
the Linux x64 rpm (package SHA-256
`339bbc605ab1df57e24a5b587f6641b30437f3391e522a6653f6a6dd0578bb2a`),
which build the same command. The fixture is 1682 characters long with
SHA-256
`55e3c6965316d7ad564f984ad44c0b2fa89bc1026d2c1182d4bd6d6d38d6ead1`. The
production artifact policy sends the probe without a `RELEASE` section,
which is the only form the fixture needs. The client warns about a glibc
older than 2.28.

## Adaptation

No server-side behavior change was required in `src/source_server.py`.
The release pins the identities above and adopts the release scheme of
the [upgrade policy](UPGRADE_POLICY.md#6-versioning-and-release): the
tag, the bundle name and `tool_version` are the ZCode version, and the
CLI reports that version from the bundled metadata. The README and the
upgrade policy carry no version.

## Earlier evidence for ZCode 4.2.1

- 2026-12-15: the integration suite passed on the real kernel
  `3.10.0-1160.el7.x86_64` (fresh installation and a cross-version upgrade
  from 4.2.0 with rollback), and the desktop acceptance was confirmed with
  the helper of that day, whose hook still carried the 3.16.2 probe text.
  That acceptance shows that the preinstalled server with the private
  runtime works with the 4.2.1 client; it does not show that the hook took
  effect.
- 2026-12-18: the 4.2.1 desktop was found to build a different probe
  command, 1682 characters instead of the 1107 of the 3.16.2 fixture.
  Connections had worked because the 4.2.1 client only warns about an old
  glibc. The fixture was replaced from the official desktop packages, and
  the suite passed on the real kernel and in a `centos:7` container.
- 2026-12-21: the release pipeline passed in a `centos:7` container on
  kernel `7.0.0-1024-azure` (fresh installation and a same-version repair
  from the previous bundle), and the Windows installer and the Linux rpm
  were confirmed to build the same command.
- 2026-12-22: the user repaired the real installation with the published
  bundle of that day, status reported `"ready": true`, and confirmed the
  desktop acceptance: the glibc warning no longer appeared, and connection
  and reconnection, files, terminal, search, Git status, and task
  persistence across a disconnect worked. Host reboot was not performed.

This evidence belongs to the bundles that carried the 4.2.1 support before
this release. They differ from release v4.2.1 in the CLI version source
and the documents only; the helper, the hook, the probe fixture and the
runtime are byte-identical. The validation of release v4.2.1 itself is
recorded in the revalidation section below, which the release pipeline
fills in.

## Revalidation (2026-12-22)

Generated by the release automation. The official 4.2.1 server archive and the pinned runtime are unchanged; no new ZCode version is supported. The probe fixture is the exact command built by buildSourceServerProbeCommand in the desktop Host bundle, extracted statically from the official ZCode 4.2.1 Windows x64 installer (package SHA-256 8278b01ca8a12abf2592d2680ff19870dfa0c0e2c39a8e3d94e1ba8c9882b0d8, app.asar SHA-256 38617e26ec69dc92c448d32209fc02cd29e09718b173f9aabf09885059335aa4) and the Linux x64 rpm (package SHA-256 339bbc605ab1df57e24a5b587f6641b30437f3391e522a6653f6a6dd0578bb2a), which build the same command. It is identical to the previous fixture (1682 characters). The client warns about a glibc older than 2.28.

Automated checks passed on 2026-12-22. They ran on the runner and, except for ShellCheck, again in a centos:7 container on kernel `7.0.0-1024-azure` (GitHub-hosted Linux 20261214.36.1):

- Syntax checks, CLI regressions, all the Python unit tests and ShellCheck.
- Fresh-install integration with the official 4.2.1 archive: preparation without activation, repeated installation, native modules and PTY, search tools, immutable release integrity, the exact SSH probe and wrapper, corruption fallback, daemon handshake with prepared credential storage, activation-fault rollback, incomplete recovery followed by explicit repair, crash and stale-state recovery, and profile-preserving uninstall.
- A same-version repair from release v0.2.10 refreshed the versioned state and support files in place.

The official server archive and the pinned runtime are unchanged from the previous release; no new ZCode version is supported.
Windows desktop acceptance was not performed; it is not part of the release gate. Host reboot recovery is not tested.
