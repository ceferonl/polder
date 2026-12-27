# SPDX-License-Identifier: MPL-2.0
# The spike builds the pinned commit of S3 Sentinel itself, in the way of its own Dockerfile.
FROM docker.io/library/golang:1.25-trixie@sha256:2c4c60ef415fbfa5e90300722293bef36c5e63fae17570ce18f580af933dbd73 AS builder
ARG COMMIT=845e67b66c5666ca4cafa3b038d7c8504d251ad3
WORKDIR /src
# A fetch by commit ID gives exactly that content, because git checks the hash.
RUN git init --quiet . \
    && git fetch --quiet --depth 1 https://github.com/nclaeys/s3sentinel "$COMMIT" \
    && git checkout --quiet FETCH_HEAD \
    && test "$(git rev-parse HEAD)" = "$COMMIT"
RUN CGO_ENABLED=0 go build -trimpath -o /s3sentinel ./cmd/s3sentinel

FROM dhi.io/static:20250419@sha256:a8b4393a4c9022a9cd165ccb713bb5bb9cd6c847e5e93015c9b37c82cd6ef83c
COPY --from=builder /s3sentinel /usr/local/bin/s3sentinel
EXPOSE 8080 8090 9090
ENTRYPOINT ["/usr/local/bin/s3sentinel"]
