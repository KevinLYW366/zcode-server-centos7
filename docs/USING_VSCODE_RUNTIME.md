# Importing the vscode-server-centos7 Runtime

The x64 release archive of
[MikeWang000000/vscode-server-centos7](https://github.com/MikeWang000000/vscode-server-centos7)
is the GNU runtime source of this project. The verified 1.137.0 archive has
this SHA256:

```text
1ee04fef60c35af3aa981ecba7d44b631a45b2ee611394edcdaa68d7abe2ed8a
```

It contains a glibc 2.44 loader built for a Linux 3.10 minimum kernel and
libstdc++ 6.0.36, which satisfy the current ZCode Node.js requirements of
GLIBC 2.28, GLIBCXX 3.4.21, and CXXABI 1.3.9. The loader locates the matching
GNU runtime next to itself, which matters because changing the RPATH of the
current ZCode Node.js makes that binary crash: `zcode-centos7` changes only
`PT_INTERP` and leaves the original RPATH/RUNPATH untouched. The archive has
no standalone patchelf, so the importer adds the official statically linked
patchelf 0.18.0 x86-64 release after verifying this SHA256:

```text
ce84f2447fb7a8679e58bc54a20dc2b01b37b5802e12c57eece772a6f14bf3f0
```

## Import or build from a source checkout

Release bundles already include the runtime; these commands are for a
repository checkout, run from its root. Both input archives are checked
against the SHA256 values above, and the runtime archive is written below
`dist/`.

```bash
curl -fLO https://github.com/MikeWang000000/vscode-server-centos7/releases/download/1.137.0/vscode-server_1.137.0_x64.tar.gz
make runtime VSCODE_ARCHIVE="$PWD/vscode-server_1.137.0_x64.tar.gz"
```

To avoid a network request, download patchelf separately and set
`PATCHELF_ARCHIVE` for either form. The underlying script call is:

```bash
PATCHELF_ARCHIVE=/path/to/patchelf-0.18.0-x86_64.tar.gz \
  scripts/import-vscode-runtime.sh ./vscode-server_1.137.0_x64.tar.gz dist
```

The importer extracts only the private GNU runtime libraries. It does not
copy or redistribute the VS Code CLI, VS Code Server, ZCode Server, or ZCode
Node.js, and installs nothing below `~/.zcode`. Unpack the runtime archive
before passing it to an installer:

```bash
mkdir -p build/runtime
tar -xzf dist/zcode-centos7-runtime-*.tar.gz -C build/runtime --strip-components=1
bin/zcode-centos7 --runtime-dir build/runtime source-server install --archive "$PWD/zcode-server-linux-x64.tar.gz"
```

Always run the integration test against a temporary ZCode root before
modifying a real installation; the commands are in the
[upgrade policy, Section 5](UPGRADE_POLICY.md#5-validation-evidence).

## Runtime layout

```text
runtime/
├── manifest.env
├── SHA256SUMS
├── bin/
│   └── patchelf
├── lib/
│   ├── ld-linux-x86-64.so.2
│   ├── libc.so.6
│   ├── libstdc++.so.6
│   ├── libgcc_s.so.1
│   └── ...
└── licenses/
```

The installer validates every file listed in `SHA256SUMS` before using the
runtime. Redistributed runtimes must retain the upstream license notices,
exact source versions, patches, checksums, and reproducible build
instructions.
