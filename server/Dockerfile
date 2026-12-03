# Hippocampus Memory: the access service.
#
# The base, the agents file and the file of created agents are not part of the
# image. They are mounted into /data when the container runs. See README.md,
# "Deploying on a server".

FROM python:3.12-slim

# git records every write as a commit.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN pip install --no-cache-dir .

# HIPPOCAMPUS_AGENTS_STORE is kept out of /data/cache: the cache holds files
# that are rebuilt at will, and the agents created through the service are not.
# To keep a copy of the base on GitHub, also give the container
# HIPPOCAMPUS_BACKUP_REMOTE and HIPPOCAMPUS_BACKUP_TOKEN; see README.md.
ENV HIPPOCAMPUS_BASE=/data/base \
    HIPPOCAMPUS_DATA_DIR=/data/cache \
    HIPPOCAMPUS_AGENTS_FILE=/data/agents.yml \
    HIPPOCAMPUS_AGENTS_STORE=/data/agents.json \
    HIPPOCAMPUS_HOST=0.0.0.0 \
    HIPPOCAMPUS_PORT=8000

EXPOSE 8000
VOLUME ["/data"]

# The service runs as an unprivileged user, so that the files it creates in
# the mounted base belong to user id 1000 instead of root. That is usually the
# account that runs the container. For another owner, start the container with
# --user <uid>:<gid>.
RUN useradd --create-home --uid 1000 hippocampus
USER hippocampus

# One worker process: writes are serialized inside the process.
CMD ["hippocampus", "serve"]
