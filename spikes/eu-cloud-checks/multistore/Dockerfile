# SPDX-License-Identifier: MPL-2.0
# Multistore v0.8.0 has no image of its own server (docs/deployment/server.md), so the spike builds the binary.
FROM docker.io/library/rust:1-trixie@sha256:d8efef4176c256ac3b3a94cb964ce570e37906df5a818b4e8a0993a886b5932f AS builder
ARG COMMIT=816ed4067cd8d629bfbb783aabef82f9b4b1c3ac
WORKDIR /src
# A fetch by commit ID gives exactly that content, because git checks the hash.
RUN git init --quiet . \
    && git fetch --quiet --depth 1 https://github.com/developmentseed/multistore "$COMMIT" \
    && git checkout --quiet FETCH_HEAD \
    && test "$(git rev-parse HEAD)" = "$COMMIT"
RUN cargo build --release --locked --package multistore-server

FROM dhi.io/debian-base:trixie@sha256:2992baf724ad29cd76cb26638e1d5131db8c09f48fef78dc295741fe36b62816
COPY --from=builder /src/target/release/multistore-server /usr/local/bin/multistore-server
EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/multistore-server"]
