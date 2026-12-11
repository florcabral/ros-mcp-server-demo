#!/usr/bin/env bash

set -eo pipefail

readonly ROS_SETUP=/opt/ros/jazzy/setup.bash
readonly TURTLESIM_SETUP=/snap/turtlesim/current/opt/ros/jazzy/setup.bash
readonly ROSBRIDGE_ADDRESS=${ROSBRIDGE_ADDRESS:-127.0.0.1}
readonly ROSBRIDGE_PORT=${ROSBRIDGE_PORT:-9090}
readonly LOCK_FILE=${XDG_RUNTIME_DIR:-/tmp}/ros-mcp-server-demo.lock

if [[ ! -f "$ROS_SETUP" ]]; then
    printf 'Missing ROS setup: %s\n' "$ROS_SETUP" >&2
    exit 1
fi

if [[ ! -f "$TURTLESIM_SETUP" ]]; then
    printf 'Missing turtlesim snap setup: %s\n' "$TURTLESIM_SETUP" >&2
    exit 1
fi

source "$ROS_SETUP"
source "$TURTLESIM_SETUP"
set -u

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    printf 'Another local demo launcher is already running.\n' >&2
    printf 'Stop it before starting a second instance.\n' >&2
    exit 1
fi

if ! ros2 pkg prefix rosbridge_server >/dev/null 2>&1; then
    printf 'rosbridge_server is not installed for ROS Jazzy\n' >&2
    exit 1
fi

if ss -ltn "sport = :$ROSBRIDGE_PORT" | grep -q ":$ROSBRIDGE_PORT"; then
    printf 'Port %s is already in use; rosbridge may still be running.\n' \
        "$ROSBRIDGE_PORT" >&2
    printf 'Stop the existing process before starting the demo again.\n' >&2
    exit 1
fi

turtlesim_pid=
rosbridge_pid=

cleanup() {
    if [[ -n "$rosbridge_pid" ]] && kill -0 "$rosbridge_pid" 2>/dev/null; then
        kill "$rosbridge_pid"
    fi
    if [[ -n "$turtlesim_pid" ]] && kill -0 "$turtlesim_pid" 2>/dev/null; then
        kill "$turtlesim_pid"
    fi
    wait "$rosbridge_pid" "$turtlesim_pid" 2>/dev/null || true
}

trap cleanup EXIT INT TERM

printf 'Starting turtlesim and rosbridge...\n'
turtlesim &
turtlesim_pid=$!

ros2 launch rosbridge_server rosbridge_websocket_launch.xml \
    "address:=$ROSBRIDGE_ADDRESS" \
    "port:=$ROSBRIDGE_PORT" &
rosbridge_pid=$!

printf 'turtlesim PID: %s\n' "$turtlesim_pid"
printf 'rosbridge PID: %s\n' "$rosbridge_pid"
printf 'rosbridge URL: ws://%s:%s\n' "$ROSBRIDGE_ADDRESS" "$ROSBRIDGE_PORT"
printf '\nKeep this terminal open.\n'
printf 'Run demo_agent.py from a second terminal.\n'
printf 'CPU inference can take 1-2 minutes before the turtle starts moving.\n\n'

set +e
wait -n "$turtlesim_pid" "$rosbridge_pid"
status=$?
set -e
printf 'A demo process exited with status %s; stopping the remaining process.\n' \
    "$status" >&2
exit "$status"
