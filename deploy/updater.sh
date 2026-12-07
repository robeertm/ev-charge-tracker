#!/bin/sh
# EV Charge Tracker — container self-update helper.
#
# WHY THIS EXISTS
# ---------------
# A container cannot replace its own image from the inside: the process
# doing the replacing would be killed by the replacement. So the app
# cannot update itself, and telling the owner to "run docker compose
# pull" assumes they are sitting at a shell on the host. Someone driving
# through Australia with the server in Spain is not.
#
# So this runs as a small sibling container next to the app, and the app
# asks it for an update by dropping a file into a shared volume.
#
# WHY A FILE AND NOT AN API
# -------------------------
# The app never gets Docker access. It writes a marker; this loop reads
# it. That is the same drop-box shape the release broker uses, and it
# means a compromised web app cannot ask Docker for anything at all.
#
# 🔴 THE FILE IS A TRIGGER, NOT AN INSTRUCTION. Its contents are never
# read into a command. Everything this script may do is written here,
# fixed: pull THIS project's images and recreate THIS service. Even a
# fully compromised app can therefore only ever cause "update to the
# published image" — never an arbitrary container, image or command.
#
# 🔴 --no-deps IS NOT OPTIONAL. Without it compose also recreates the
# services the app depends on, which in some setups includes the thing
# this script is talking through — it would cut its own line mid-update.
set -eu

INBOX="${EV_UPDATER_INBOX:-/inbox}"
PROJECT="${EV_UPDATER_PROJECT:-/project}"
SERVICE="${EV_UPDATER_SERVICE:-ev-charge-tracker}"
# The sign-in window of "Add XPENG". In current compose files it is part of
# the stack: kept running (it idles as a small web server) and updated with
# the app. Older compose files keep it in the profile "signin-helper": there
# it is started on demand and only updated when it is there at all.
HELPER_SERVICE="${EV_UPDATER_HELPER_SERVICE:-ev-signin-helper}"
INTERVAL="${EV_UPDATER_INTERVAL:-5}"
# On-demand sign-in helper: stopped again when nobody asked for it for this
# long (seconds). The app stops it itself after a sign-in; this is the net.
HELPER_IDLE_STOP="${EV_UPDATER_HELPER_IDLE_STOP:-1800}"

# 🔴 THE PROJECT NAME MUST BE PINNED.
#
# Compose derives it from the working directory, and ours is the mount
# point "/project" — not the host directory the stack was created from.
# Left to guess, compose believes it is looking at a DIFFERENT project,
# creates a second set of networks and volumes and then collides on the
# fixed container name:
#
#   Error response from daemon: Conflict. The container name
#   "/ev-charge-tracker" is already in use ...
#
# Measured, not imagined: the first live run of this script failed
# exactly there, with the app left running on the old version.
#
# So we ask Docker who we are. Our own container carries the compose
# labels, including the host path the stack really lives at — which is
# also what relative paths in the compose file have to resolve against,
# because the daemon binds host paths, not ours.
ermittle_projekt() {
    selbst="$(hostname)"
    PROJEKT="$(docker inspect --format \
        '{{index .Config.Labels "com.docker.compose.project"}}' \
        "$selbst" 2>/dev/null || true)"
    HOSTDIR="$(docker inspect --format \
        '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' \
        "$selbst" 2>/dev/null || true)"
}

compose_args() {
    # Three flags, and each one is here because leaving it out broke a
    # real run:
    #
    #   -f                  the file WE can read (our mount), not the
    #                       host path, which does not exist in here.
    #   --project-name      or compose invents one from "/project", finds
    #                       no existing stack and collides on the
    #                       container name.
    #   --project-directory the HOST path, because the daemon resolves
    #                       relative bind mounts against it.
    #
    # 🔴 And --env-file, because --project-directory also moves where
    # compose looks for ".env" — to a host path we cannot read. The very
    # next run then died on "required variable SECRET_KEY is missing".
    set -- -f "$PROJECT/docker-compose.yml"
    [ -n "${PROJEKT:-}" ] && set -- "$@" --project-name "$PROJEKT"
    [ -n "${HOSTDIR:-}" ] && set -- "$@" --project-directory "$HOSTDIR"
    [ -f "$PROJECT/.env" ] && set -- "$@" --env-file "$PROJECT/.env"
    printf '%s\n' "$@"
}

helfer_ist_standard() {
    # Listed without any profile = part of this stack (current compose
    # files). A compose file that keeps it in the profile "signin-helper"
    # lists it only with that profile switched on.
    # shellcheck disable=SC2046
    docker compose $(compose_args) config --services 2>/dev/null \
        | grep -qx "$HELPER_SERVICE"
}

helfer_definiert() {
    # In the compose file at all, part of the stack or in the old profile.
    # Not there = the owner removed it on purpose: the app then says so
    # instead of offering a button that cannot work.
    # shellcheck disable=SC2046
    docker compose $(compose_args) --profile signin-helper config --services 2>/dev/null \
        | grep -qx "$HELPER_SERVICE"
}

helfer_vorhanden() {
    # A container of THIS project for the fixed service, running or not.
    [ -n "${PROJEKT:-}" ] || return 1
    da="$(docker ps -aq \
        --filter "label=com.docker.compose.project=$PROJEKT" \
        --filter "label=com.docker.compose.service=$HELPER_SERVICE" 2>/dev/null || true)"
    [ -n "$da" ]
}

aktualisiere_helfer() {
    # Fixed service name, never taken from the request. A failure here
    # leaves the app updated and is only logged (the helper keeps its old
    # version).
    #
    #   part of the stack      pull + up: created if missing, kept current
    #                          and running
    #   profile, running       pull + up: same version as the app
    #   profile, stopped       pull only: the next start is quick and current
    #   profile, never started nothing: no browser download for an install
    #                          that never asked for it
    [ -n "${PROJEKT:-}" ] || return 0
    if helfer_ist_standard || helfer_laeuft; then
        echo "[updater] $(date -u +%FT%TZ) sign-in helper" >> "$LOG"
        # shellcheck disable=SC2046
        if docker compose $(compose_args) --profile signin-helper pull "$HELPER_SERVICE" >> "$LOG" 2>&1 \
           && docker compose $(compose_args) --profile signin-helper up -d --no-deps "$HELPER_SERVICE" >> "$LOG" 2>&1; then
            echo "[updater] sign-in helper updated" >> "$LOG"
        else
            echo "[updater] sign-in helper update FAILED (app is updated)" >> "$LOG"
        fi
    elif helfer_vorhanden; then
        echo "[updater] $(date -u +%FT%TZ) sign-in helper (sleeping): fetch only" >> "$LOG"
        # shellcheck disable=SC2046
        docker compose $(compose_args) --profile signin-helper pull "$HELPER_SERVICE" >> "$LOG" 2>&1 \
            || echo "[updater] sign-in helper fetch FAILED (app is updated)" >> "$LOG"
    fi
}

REQUEST="$INBOX/update.request"
STATUS="$INBOX/update.status"
LOG="$INBOX/update.log"
# On-demand sign-in helper. Two fixed markers, same rule as the
# update request: a trigger, never an instruction. The service name is the
# fixed HELPER_SERVICE above, whatever the marker contains.
HELPER_START="$INBOX/signin-helper.request"
HELPER_STOP="$INBOX/signin-helper.stop"
HELPER_STATUS="$INBOX/signin-helper.status"
# Epoch seconds of the last start request, 0 = not started by this script.
HELPER_SINCE=0

schreibe_status() {
    # state, plus an optional detail line. Read by the app for the UI.
    printf '{"state":"%s","detail":"%s","at":"%s"}\n' \
        "$1" "$(printf '%s' "${2:-}" | tr -d '"\\')" \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$STATUS.tmp"
    mv "$STATUS.tmp" "$STATUS"
}

schreibe_helfer_status() {
    # Same shape as schreibe_status, own file: the app reads it to show
    # progress. Its existence also tells the app that THIS updater can start
    # the helper on demand (an older updater never writes it).
    printf '{"state":"%s","detail":"%s","at":"%s"}\n' \
        "$1" "$(printf '%s' "${2:-}" | tr -d '"\\')" \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$HELPER_STATUS.tmp"
    mv "$HELPER_STATUS.tmp" "$HELPER_STATUS"
}

helfer_laeuft() {
    [ -n "${PROJEKT:-}" ] || return 1
    laeuft="$(docker ps -q \
        --filter "label=com.docker.compose.project=$PROJEKT" \
        --filter "label=com.docker.compose.service=$HELPER_SERVICE" 2>/dev/null || true)"
    [ -n "$laeuft" ]
}

starte_helfer() {
    # Fixed service, fixed profile. Already running: only keep it alive.
    HELPER_SINCE="$(date +%s)"
    if helfer_laeuft; then
        schreibe_helfer_status running "already running"
        return 0
    fi
    if ! helfer_definiert; then
        HELPER_SINCE=0
        schreibe_helfer_status absent "not in the compose file"
        return 0
    fi
    schreibe_helfer_status pulling "downloading the sign-in window"
    echo "[updater] $(date -u +%FT%TZ) sign-in helper: start" >> "$LOG"
    # A failed pull is not fatal when the image is already on the host.
    # shellcheck disable=SC2046
    docker compose $(compose_args) --profile signin-helper pull "$HELPER_SERVICE" >> "$LOG" 2>&1 \
        || echo "[updater] sign-in helper pull failed, trying the local image" >> "$LOG"
    schreibe_helfer_status starting "starting"
    # shellcheck disable=SC2046
    if docker compose $(compose_args) --profile signin-helper up -d --no-deps "$HELPER_SERVICE" >> "$LOG" 2>&1; then
        schreibe_helfer_status running "started"
        echo "[updater] sign-in helper running" >> "$LOG"
    else
        HELPER_SINCE=0
        schreibe_helfer_status failed "start failed - see update.log"
        echo "[updater] sign-in helper start FAILED" >> "$LOG"
    fi
}

stoppe_helfer() {
    HELPER_SINCE=0
    if helfer_ist_standard; then
        # Part of the stack: between sign-ins it is a small idle web server
        # and stays, so the next sign-in opens at once.
        schreibe_helfer_status running "part of the stack"
        return 0
    fi
    schreibe_helfer_status stopping "stopping"
    echo "[updater] $(date -u +%FT%TZ) sign-in helper: stop" >> "$LOG"
    # The image stays, so the next start is quick.
    # shellcheck disable=SC2046
    if docker compose $(compose_args) --profile signin-helper stop "$HELPER_SERVICE" >> "$LOG" 2>&1; then
        schreibe_helfer_status stopped "stopped"
    else
        schreibe_helfer_status failed "stop failed - see update.log"
    fi
}

bediene_helfer() {
    [ -n "${PROJEKT:-}" ] || { rm -f "$HELPER_START" "$HELPER_STOP"; return 0; }
    if [ -f "$HELPER_STOP" ]; then
        rm -f "$HELPER_STOP"
        # A start request that arrived with it wins: the driver is back.
        if [ ! -f "$HELPER_START" ]; then
            stoppe_helfer
        fi
    fi
    if [ -f "$HELPER_START" ]; then
        # Out of the way FIRST, like the update request.
        rm -f "$HELPER_START"
        starte_helfer
    fi
    if [ "$HELPER_SINCE" -gt 0 ] \
       && [ $(( $(date +%s) - HELPER_SINCE )) -ge "$HELPER_IDLE_STOP" ]; then
        echo "[updater] sign-in helper idle - stopping" >> "$LOG"
        stoppe_helfer
    fi
}

mkdir -p "$INBOX"
ermittle_projekt
if [ -z "${PROJEKT:-}" ]; then
    # Started outside compose, or without the socket. Say so instead of
    # letting the first update fail with a name conflict.
    schreibe_status unconfigured "compose labels not readable"
    echo "[updater] no compose labels — cannot pin the project name" >> "$LOG"
else
    schreibe_status idle "waiting"
    if helfer_definiert; then
        schreibe_helfer_status idle "waiting"
    else
        schreibe_helfer_status absent "not in the compose file"
    fi
fi
echo "[updater] watching $REQUEST (service=$SERVICE, project=$PROJEKT, dir=$HOSTDIR)" >> "$LOG"

while true; do
    bediene_helfer
    if [ -f "$REQUEST" ]; then
        # Take the request out of the way FIRST. If anything below dies,
        # we must not spin on the same request forever.
        rm -f "$REQUEST"
        schreibe_status pulling "docker compose pull"
        echo "[updater] $(date -u +%FT%TZ) pull" >> "$LOG"
        # shellcheck disable=SC2046  # word splitting is the point here
        if ! docker compose $(compose_args) pull "$SERVICE" >> "$LOG" 2>&1; then
            schreibe_status failed "pull failed — see update.log"
            echo "[updater] pull FAILED" >> "$LOG"
            sleep "$INTERVAL"
            continue
        fi
        schreibe_status restarting "docker compose up -d --no-deps"
        echo "[updater] $(date -u +%FT%TZ) recreate" >> "$LOG"
        # From here the app container is replaced and stops answering.
        # Its next start reports the new version; that is the signal the
        # page polls for. Writing "done" is best effort — the app may
        # already be gone by the time we get here, which is fine.
        # shellcheck disable=SC2046
        if docker compose $(compose_args) up -d --no-deps "$SERVICE" >> "$LOG" 2>&1; then
            schreibe_status done "recreated"
            echo "[updater] done" >> "$LOG"
            aktualisiere_helfer
        else
            schreibe_status failed "recreate failed — see update.log"
            echo "[updater] recreate FAILED" >> "$LOG"
        fi
    fi
    sleep "$INTERVAL"
done
