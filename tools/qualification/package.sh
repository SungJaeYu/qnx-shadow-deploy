#!/bin/sh
# Package previously built artifacts for use on the matching target.
set -eu
if [ "$#" -ne 4 ] || [ ! -s "$4" ]; then
    echo "Usage: $0 BUILD_DIR NEW_KIT_DIR BUILD_SOURCE_SHA BUILD_DESCRIPTION_FILE" >&2
    exit 2
fi
here=$(cd "$(dirname "$0")" && pwd -P)
source_dir=$(cd "$here/../.." && pwd -P)
build=$(cd "$1" && pwd -P)
revision=$(git -C "$source_dir" rev-parse HEAD)
if [ "$revision" != "$3" ] || ! git -C "$source_dir" diff --quiet HEAD --; then
    echo 'Build source SHA must match the clean tracked source checkout' >&2
    exit 2
fi
mkdir "$2"
kit=$(cd "$2" && pwd -P)
mkdir -p "$kit/bin" "$kit/tools/qualification" "$kit/examples/temperature" "$kit/examples/interlock"
for executable in shadow-demo shadow-worker shadow-candidate shadowctl shadow-interlock \
    shadow-interlock-worker shadow-scalar-worker shadow-scalar-candidate shadow-example-producer shadow-receive-authority
do
    [ -x "$build/$executable" ]
    cp "$build/$executable" "$kit/bin"
done
for manifest in candidate temperature interlock; do
    cp "$build/$manifest.manifest" "$kit/bin"
done
cp "$here/run.sh" "$kit/tools/qualification"
for profile in temperature interlock; do
    cp "$source_dir/examples/$profile/profile.conf" "$kit/examples/$profile"
done
printf '%s\n' "$revision" >"$kit/source.sha"
{
    printf 'source_sha=%s\n' "$revision"
    cat "$4"
    uname -a
    awk '/^(CMAKE_(BUILD_TYPE|CXX_COMPILER|C_COMPILER|TOOLCHAIN_FILE)(:|_TARGET:)|SHADOW_SANITIZERS:)/' "$build/CMakeCache.txt"
} >"$kit/build-info.txt"
(
    cd "$kit"
    python3 - <<'PY' >SHA256SUMS
import hashlib
from pathlib import Path

for path in sorted(Path(".").rglob("*")):
    if path.is_file() and path.name != "SHA256SUMS":
        print(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path}")
PY
)
