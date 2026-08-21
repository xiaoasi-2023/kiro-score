#!/bin/sh
set -eu

if [ "$(id -u)" = "0" ]; then
    exec gosu kiro "$@"
fi

exec "$@"
