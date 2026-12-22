# ZCode 4.2.1 validation record

Release v4.2.1: a routine adaptation for the official ZCode 4.2.1 server
archive, validated on 2026-12-22.

## Pinned inputs

- [Official release descriptor](https://cdn-zcode.z.ai/zcode/electron/releases/4.2.1/source-server-release.json).
- [Official Linux x64 archive](https://cdn-zcode.z.ai/zcode/electron/releases/4.2.1/zcode-server-linux-x64.tar.gz).
- Size: 97,769,829 bytes.
- SHA-256: `90677883f1b053924541d9fde6ccb9d544f11b8a5f07b8c7570d232a10ba2eb2`.
- Runtime identity: `vscode-1.137.0-glibc-2.44-libstdcxx-6.0.36-x86_64` (unchanged).

## Client SSH probe

The probe fixture `src/ssh_probe.sh` is the exact command built by
`buildSourceServerProbeCommand` in the desktop Host bundle, extracted
statically from the official ZCode 4.2.1 Windows x64 installer (package
SHA-256
`8278b01ca8a12abf2592d2680ff19870dfa0c0e2c39a8e3d94e1ba8c9882b0d8`,
app.asar SHA-256
`38617e26ec69dc92c448d32209fc02cd29e09718b173f9aabf09885059335aa4`) and
the Linux x64 rpm (package SHA-256
`339bbc605ab1df57e24a5b587f6641b30437f3391e522a6653f6a6dd0578bb2a`),
which build the same command. It is identical to the previous fixture
(1682 characters, SHA-256
`55e3c6965316d7ad564f984ad44c0b2fa89bc1026d2c1182d4bd6d6d38d6ead1`).
The production artifact policy sends the probe without a `RELEASE`
section, which is the only form the fixture needs. The client warns about
a glibc older than 2.28.

## Archive comparison

A file-by-file comparison with the official 4.2.0 archive found:

- All 13 ELF files are byte-identical; none was added or removed, so the
  patch targets keep the hashes pinned in
  [compatibility.json](../compatibility.json). `bin/zcode` is
  byte-identical as well.
- `manifest.json` keeps the 22.16.0 Node version and the component shape.
  `ZCODE_MIN_COMPATIBLE_VERSION` is `"4.2.1"`, where 4.2.0 declared
  `"4.2.0"`; the option markers used by the helper keep their counts.
- 6 files added, 0 removed, 56 changed in place; none of them is an ELF
  file. No server-side behavior change was required in
  `src/source_server.py`; the release pins the new identities.

## Validation

Automated checks passed on 2026-12-22 on the GitHub runner and, except
for ShellCheck, again in a `centos:7` container on kernel
`7.0.0-1024-azure`:

- Syntax checks, CLI regressions, all Python unit tests and ShellCheck.
- The integration suite with the official 4.2.1 archive in a temporary
  HOME: fresh and repeated installation, repair, the exact SSH probe and
  its fallback, daemon handshake, rollback and recovery, and uninstall.
- A same-version repair from the previously published bundle.

The same suite passed with the published bundle on a real CentOS 7 host
(kernel `3.10.0-1160.el7.x86_64`): a fresh installation and a
same-version repair.

Desktop acceptance was confirmed by the user on 2026-12-22, after
repairing the real installation with this release. Host reboot recovery
was not tested.
