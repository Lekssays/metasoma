#!/usr/bin/env bash
# Builds metasoma-pi-bench.tar.gz: the unchanged benchmark code plus offline
# wheels, so the Raspberry Pi needs neither internet nor pip.
set -euo pipefail

readonly TORCH_INDEX="https://download.pytorch.org/whl/cpu"
# Same torch release as the x86 reference run in Table 10.
readonly PACKAGES=("torch==2.11.0+cpu" "numpy==2.4.6" "cryptography==51.0.1")
# Raspberry Pi OS 12 Bookworm ships Python 3.11, 13 Trixie ships 3.13.
readonly PYTHONS=(3.11 3.13)

usage="usage: build.sh OUT_DIR [ARCH]   (ARCH defaults to aarch64)"
out_dir=$(realpath "${1:?$usage}")
arch=${2:-aarch64}
pip=${PIP:-pip}
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
pkg="$out_dir/metasoma-pi-bench"

rm -rf "$pkg"
mkdir -p "$pkg/benchmarks" "$pkg/training"
cp "$repo/benchmarks/pi_benchmark.py" "$pkg/benchmarks/"
cp "$repo/training/models_r2.py" "$pkg/training/"
cp "$here/run.sh" "$here/README.md" "$pkg/"

for py in "${PYTHONS[@]}"; do
  "$pip" download --quiet --only-binary=:all: \
    --platform "manylinux_2_28_$arch" --platform "manylinux_2_17_$arch" \
    --platform "manylinux2014_$arch" --python-version "$py" \
    --index-url "$TORCH_INDEX" --extra-index-url https://pypi.org/simple \
    --dest "$pkg/wheels/$arch-cp${py/./}" "${PACKAGES[@]}"
done

git -C "$repo" describe --always --dirty > "$pkg/COMMIT"
(cd "$pkg" && find . -type f ! -name SHA256SUMS -print0 | sort -z \
  | xargs -0 sha256sum > SHA256SUMS)
tar -C "$out_dir" -czf "$out_dir/metasoma-pi-bench-$arch.tar.gz" \
  metasoma-pi-bench
echo "Built $out_dir/metasoma-pi-bench-$arch.tar.gz"
