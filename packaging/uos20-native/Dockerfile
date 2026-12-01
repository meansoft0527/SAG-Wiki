FROM --platform=linux/amd64 debian:bookworm-slim AS runtime
RUN apt-get -o Acquire::Retries=5 update && apt-get -o Acquire::Retries=5 install -y --no-install-recommends libwebkit2gtk-4.1-0 libayatana-appindicator3-1 libxdo3 libglu1-mesa libglut3.12 libgomp1 libatomic1 ca-certificates shared-mime-info gsettings-desktop-schemas fonts-noto-cjk && rm -rf /var/lib/apt/lists/*
FROM runtime AS builder
COPY install-build-deps.sh /usr/local/bin/install-build-deps
RUN --mount=type=cache,target=/var/cache/apt sh /usr/local/bin/install-build-deps build-essential pkg-config libssl-dev libwebkit2gtk-4.1-dev libayatana-appindicator3-dev libxdo-dev librsvg2-dev patchelf file unzip python3 curl git xz-utils
RUN curl --retry 5 --retry-all-errors -fsSL https://nodejs.org/dist/v24.13.0/node-v24.13.0-linux-x64.tar.xz | tar -xJ --strip-components=1 -C /usr/local
ENV CARGO_HOME=/cargo RUSTUP_HOME=/rustup PATH=/cargo/bin:$PATH
RUN curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain 1.98.1
COPY --from=runtime / /runtime-root/
WORKDIR /work
ENV CARGO_BUILD_JOBS=2 CARGO_TARGET_DIR=/target TAURI_LINUX_AYATANA_APPINDICATOR=1
CMD ["sh", "packaging/uos20-native/build.sh"]
