#!/bin/bash
# Run Pi assembly tools with the SDK, BSP and firmware supplied by the operator.
set -euo pipefail
: "${SHADOW_PI4_BSP:?Set SHADOW_PI4_BSP to the extracted QNX Pi 4 BSP directory}"
: "${SHADOW_PI4_FIRMWARE:?Set SHADOW_PI4_FIRMWARE to the pinned Pi boot firmware directory}"
sdk=${SHADOW_QNX_SDP:-$HOME/qnx800}
license=${SHADOW_QNX_LICENSE:-$HOME/.qnx/license}
image=${SHADOW_QNX_IMAGE:-shadowdeploy-qnx-host:24.04}
docker=${SHADOW_DOCKER:-docker}
root=$(cd "$(dirname "$0")/../.." && pwd -P)
sdk=$(cd "$sdk" && pwd -P)
license=$(cd "$license" && pwd -P)
bsp=$(cd "$SHADOW_PI4_BSP" && pwd -P)
firmware=$(cd "$SHADOW_PI4_FIRMWARE" && pwd -P)
case "$root$sdk$license$bsp$firmware" in
    *,*) echo 'Docker mount paths must not contain commas.' >&2; exit 2 ;;
esac
test -f "$sdk/qnxsdp-env.sh"
test -d "$bsp/prebuilt/aarch64le"
exec "$docker" run --rm --platform linux/amd64 --network none --hostname shadowdeploy-qnx \
    --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt no-new-privileges \
    --env HOME=/tmp/shadow-home --env QNX_CONFIGURATION=/tmp/shadow-home/.qnx \
    --env QNX_CONFIGURATION_EXCLUSIVE=/tmp/shadow-home/.qnx \
    --mount "type=bind,source=$root,target=/work" \
    --mount "type=bind,source=$sdk,target=/opt/qnx,readonly" \
    --mount "type=bind,source=$license,target=/tmp/shadow-home/.qnx/license" \
    --mount "type=bind,source=$bsp,target=/opt/pi4-bsp,readonly" \
    --mount "type=bind,source=$firmware,target=/opt/pi4-firmware,readonly" \
    --workdir /work "$image" bash -c 'set -eo pipefail; . /opt/qnx/qnxsdp-env.sh; exec "$@"' qnx-sdk "$@"
