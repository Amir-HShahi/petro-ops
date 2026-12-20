# Postgres with pgvector for the RAG chunk index (ADR 0014).
# pgvector is compiled on the same Alpine image the data volume was created with.
# The Debian pgvector/pgvector image would change the collations under that volume.
FROM postgres:17.11-alpine

ARG PGVECTOR_VERSION=v0.8.7

# The build tools are removed in the same layer, so the image stays small.
# OPTFLAGS="" builds for any x86-64 CPU instead of only the build machine's.
# with_llvm=no skips the JIT bitcode, which would need the image's clang-21.
RUN apk add --no-cache --virtual .pgvector-build git build-base \
    && git clone --branch "${PGVECTOR_VERSION}" --depth 1 \
        https://github.com/pgvector/pgvector.git /tmp/pgvector \
    && make -C /tmp/pgvector OPTFLAGS="" with_llvm=no \
    && make -C /tmp/pgvector install with_llvm=no \
    && rm -rf /tmp/pgvector \
    && apk del .pgvector-build
