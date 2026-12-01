# UOS 20 amd64 private-runtime DEB

Target: UOS Desktop 20 Pro, amd64, kernel 4.19, host glibc 2.28.
No Flatpak, host WebKitGTK 4.1 or replacement of host libc is required.

A compatibility test release is published and validated on Linux 4.19/glibc 2.28 with user namespaces disabled. Physical UOS acceptance remains pending. The target reports that both user-namespace sysctl interfaces are absent.
The application keeps Tauri 2 and carries a private Debian 12 GTK/WebKitGTK/glibc
runtime under `/usr/lib/sag-wiki/runtime`. All dynamic ELF executables have an absolute
private interpreter and all dynamic libraries use a private RPATH. Host commands
are not given `LD_LIBRARY_PATH`. Runtime copyright notices are included.

Build from an isolated Linux source copy (all CLI/resource outputs are overwritten
there). Do not mount the normal macOS worktree writable:

```sh
docker build --platform linux/amd64 -t sag-uos20-native-builder \
  -f packaging/uos20-native/Dockerfile packaging/uos20-native
docker run --platform linux/amd64 --name sag-uos20-build \
  -e SAG_UOS20_ISOLATED_BUILD=1 \
  -v /absolute/isolated-source:/work \
  -v sag-uos20-cargo:/cargo/registry -v sag-uos20-target:/target \
  sag-uos20-native-builder
```

Output: `release-artifacts/uos20-native/SAG-Wiki-VERSION-UOS20-amd64.deb`
and SHA-256 file. `native-root/usr/lib/sag-wiki/build.json` records source identity and
pending physical acceptance. The original host-ABI checker deliberately rejects
this format because its binaries use a private libc newer than host 2.28. Run
`verify-uos20-private-runtime.py` for this format instead.

Before publishing, install the actual DEB in a clean glibc 2.28 amd64 userspace,
run the CLI, exercise the desktop and backend with a real non-root user, and
verify WebKit child processes and actual rendering. This build uses the upstream
Tauri/WebKitGTK 4.1 default mode, without namespace sandboxing. It requires no
user namespaces or privileged helpers. App CSP and IPC permissions are unchanged.
A Docker host kernel does not prove kernel 4.19 compatibility. The target
UOS machine must still verify input methods, tray, file dialogs and real imports.
Publish only tested artifacts with matching source provenance and accurate notes.

Published compatibility release: https://github.com/meansoft0527/SAG-Wiki/releases/tag/uos20-v0.3.11-r1
Final first-run UI acceptance: https://github.com/meansoft0527/SAG-Wiki/actions/runs/46634040589

## Complete offline installation with intranet models (not yet released)

Target hardware is Phenom 9550, 16 GiB RAM, at least 500 GB free disk. Answer
generation uses an existing intranet OpenAI Chat Completions service. Credentials
are entered locally; no key belongs in build inputs, workflow inputs or releases.
The original published compatibility DEB does not include these model components.

`build-offline-components.sh OUTPUT DEFAULTS_JSON` runs only on an online Linux
amd64 builder, with `SAG_UV` pointing to verified uv 0.12.1. It stages independent
baseline CPython 3.12.13, locked document/media CPU dependencies, document OCR and
Whisper weights, private FFmpeg and BGE reranker weights. The defaults JSON has
exactly `schema: 1`, `answer_url` and `answer_model`. The model revision is recorded.
The builder runs actual scanned PDF, image OCR, audio/video and BGE probes.

`package-uos20-native.py --offline-resources OUTPUT` requires both verified Linux
components and the local model runtime. It relocates their ELF dependencies into
the private ABI and refreshes component digests after relocation. The resulting
DEB has an `-Offline` filename and `+uos20offline.1` package revision. Ordinary
compatibility builds retain their existing identity. The offline launcher disables
online app update checks. New profiles request automatic verified preparation on
first service startup; failures retain previous working components.

CPU acceptance must use a full Linux 4.19 VM, not only qemu-user: NumPy import
stalled in user-mode emulation. `SAG_UOS20_NUMERICAL_KIT` adds a prepared Python
tree to the kernel acceptance harness, using the same private libc loader as the
app. A timeout or import-only pass is never sufficient for releasing the suite.
