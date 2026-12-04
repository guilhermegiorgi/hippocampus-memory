# Hippocampus Memory: the access service.
#
# Build from the root of the repository, because the image carries the guide:
#
#     docker build -f server/Dockerfile -t hippocampus-memory .
#
# The base, the agents and their tokens are not part of the image. They live in
# the folder mounted at /data. See README.md, "Deploying on a server".

FROM python:3.12-slim

# git records every write as a commit.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# The dependencies are installed from `uv.lock`, which is the set the test
# suite runs against. `pip install .` resolved them afresh on every build,
# because the layer is rebuilt whenever the sources change, so two images built
# from the same commit could hold different libraries — and one of them could
# hold a release that came out in between and breaks on the first request. That
# is not a risk worth carrying for a service whose whole job is to be there.
COPY --from=ghcr.io/astral-sh/uv:0.7.21 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/usr/local

# The dependencies first, in a layer of their own: they change with the lock
# file, not with the code, so a change to the service does not reinstall them.
COPY server/pyproject.toml server/uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

COPY server/README.md ./
COPY server/src/ ./src/
RUN uv sync --frozen --no-editable --no-dev

# The guide every base carries, for a base created inside the container.
COPY AGENTS.md /opt/hippocampus/guide/AGENTS.md
COPY server/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

ENV HIPPOCAMPUS_BASE=/data/base \
    HIPPOCAMPUS_DATA_DIR=/data/cache \
    HIPPOCAMPUS_AGENTS_FILE=/data/agents.yml \
    HIPPOCAMPUS_AGENTS_STORE=/data/agents.json \
    HIPPOCAMPUS_INBOX_STORE=/data/inbox.json \
    HIPPOCAMPUS_CHANGES_STORE=/data/changes.json \
    HIPPOCAMPUS_VECTORS_STORE=/data/vectors.sqlite3 \
    HIPPOCAMPUS_HOST=0.0.0.0 \
    HIPPOCAMPUS_PORT=8000

EXPOSE 8000

# The service runs as an unprivileged user, so that the files it creates in the
# base belong to user id 1000 instead of root. That is usually the account that
# runs the container. For another owner, start the container with
# --user <uid>:<gid>.
#
# The folder of the data is created here and given to that user. A new volume
# mounted over it then belongs to the user too, instead of to root, and holds
# the folder of the base.
RUN useradd --create-home --uid 1000 hippocampus \
    && mkdir -p /data/base \
    && chown -R hippocampus:hippocampus /data
USER hippocampus

VOLUME ["/data"]

# One worker process: writes are serialized inside the process.
ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["hippocampus", "serve"]
