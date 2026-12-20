# ── Culinary DB — PostgreSQL 16 + pgvector + Apache AGE ───────────────────────
#
# pgvector:  vector similarity search (384-dim HNSW for recipe embeddings)
# Apache AGE: graph extension for ingredient co-occurrence / substitution graph
#
# This image is ONLY needed for Apache AGE, which does not yet support PG 17/18.
# The pgvector extension is used natively on the local PG18 instance.
#
# Build:   docker compose build
# Start:   docker compose up -d
# Stop:    docker compose down
# ─────────────────────────────────────────────────────────────────────────────

FROM pgvector/pgvector:pg16

# Install AGE build dependencies (Debian/Ubuntu base)
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        git \
        libreadline-dev \
        zlib1g-dev \
        bison \
        flex \
    && rm -rf /var/lib/apt/lists/*

# Build & install Apache AGE 1.5.0 for PostgreSQL 16
# AGE 1.5.0 is the latest stable release that supports PG 11-16.
ARG AGE_TAG=v1.5.0
RUN git clone --depth 1 --branch ${AGE_TAG} \
        https://github.com/apache/age.git /tmp/age \
    && cd /tmp/age \
    && make \
    && make install \
    && rm -rf /tmp/age

# Copy initialization scripts (run once on first container start)
COPY docker/initdb/ /docker-entrypoint-initdb.d/
