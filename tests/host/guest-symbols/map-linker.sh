#!/bin/sh
# Ask the actual Rust linker for an out-of-band map of the unmodified guest.
set -eu
exec "${PILOT_LLD:?}" "$@" "-Map=${PILOT_LINK_MAP:?}"
