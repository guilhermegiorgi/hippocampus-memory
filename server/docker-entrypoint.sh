#!/bin/sh
# Entry point of the image. It prepares an empty data folder, then runs the
# command given: the service, unless another command is asked for.
set -eu

log() { echo "hippocampus: $*"; }

# Only the service needs the data folder. A command such as "hippocampus
# token" runs as it is.
if [ "${1:-}" = "hippocampus" ] && [ "${2:-}" = "serve" ]; then
    base="${HIPPOCAMPUS_BASE:-/data/base}"
    folder="$(dirname "${HIPPOCAMPUS_DATA_DIR:-/data/cache}")"
    if [ -d "$folder" ] && [ ! -w "$folder" ]; then
        log "the folder $folder is not writable by user $(id -u), who runs the service."
        log "Give it to that user and start again: chown -R $(id -u):$(id -g) $folder"
        exit 1
    fi
    # An empty base folder with a backup remote is a base to bring back, not a
    # new one: the disk was wiped, or this is a new machine. If the remote
    # cannot be reached, stop here rather than start a new base whose history
    # would have nothing in common with the backup.
    if [ -n "${HIPPOCAMPUS_BACKUP_REMOTE:-}" ] && [ -d "$base" ] && [ -z "$(ls -A "$base")" ]; then
        if ! hippocampus backup restore --base "$base"; then
            log "could not bring the base back from its backup; not starting."
            exit 1
        fi
    fi
    # An empty data folder holds a new base, with the guide every base carries.
    created=no
    if [ -d "$base" ] && [ ! -f "$base/index.md" ]; then
        hippocampus init "$base" >/dev/null
        created=yes
        log "created a new base in $base. Fill in its index.md."
    fi
    if [ -d "$base" ] && [ ! -e "$base/AGENTS.md" ] && [ -f /opt/hippocampus/guide/AGENTS.md ]; then
        cp /opt/hippocampus/guide/AGENTS.md "$base/AGENTS.md"
    fi
    # Every write is a commit, so a new base starts with a git repository of
    # its own, holding the base as it was created.
    if [ "$created" = "yes" ] && [ "${HIPPOCAMPUS_GIT:-auto}" != "off" ]; then
        git -C "$base" init --quiet --initial-branch=main
        git -C "$base" add --all
        git -C "$base" -c user.name=hippocampus -c user.email=hippocampus@agents.hippocampus \
            commit --quiet --message "the base as created in the container"
    fi
fi

exec "$@"
