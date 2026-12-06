#!/bin/sh
# Creates the lab certificate authority on first start, then runs the service.
set -e
STATE=/data/state
if [ "$1" = "serve" ]; then
    shift
    if [ ! -f "$STATE/pki/issuing/issuing.key" ]; then
        # The container never needs the root key, so it is never written to the volume.
        python -m hollownet pki init --state "$STATE" --discard-root-key
    fi
    exec python -m hollownet serve --state "$STATE" --packs /data/packs \
        --answer-ip "${HOLLOWNET_ANSWER_IP:-127.0.0.1}" --seed "${HOLLOWNET_SEED:-hollownet}" "$@"
fi
exec python -m hollownet "$@"
