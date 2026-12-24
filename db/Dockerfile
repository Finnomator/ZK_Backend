# Same Debian release as the plain postgres:18 image, so an existing data
# directory (and its text collation) keeps working.
FROM postgres:18.7-trixie

ARG TIMESCALEDB_VERSION=2.32.3~debian13-1807

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl gnupg; \
    curl -fsSL https://packagecloud.io/timescale/timescaledb/gpgkey \
        | gpg --dearmor -o /usr/share/keyrings/timescaledb.gpg; \
    echo "deb [signed-by=/usr/share/keyrings/timescaledb.gpg] https://packagecloud.io/timescale/timescaledb/debian/ trixie main" \
        > /etc/apt/sources.list.d/timescaledb.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        "timescaledb-2-postgresql-18=${TIMESCALEDB_VERSION}" \
        "timescaledb-2-loader-postgresql-18=${TIMESCALEDB_VERSION}"; \
    apt-get purge -y --auto-remove curl gnupg; \
    rm -rf /var/lib/apt/lists/*
