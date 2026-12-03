#!/bin/sh
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
target=${1:-"$here/bin"}
mkdir -p "$target"
target=$(CDPATH='' cd -- "$target" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
tar -xzf "$here/libacars-v2.2.1.tar.gz" -C "$work"
tar -xzf "$here/dumpvdl2-v2.7.0.tar.gz" -C "$work"
cmake -S "$work/libacars-2.2.1" -B "$work/acars" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$work/local" -DCMAKE_INSTALL_LIBDIR=lib \
    -DZLIB=OFF -DLIBXML2=OFF -DJANSSON=OFF
cmake --build "$work/acars" --parallel 4
cmake --install "$work/acars"
# Select the static libacars; the only non-system shared dependency is GLib.
mkdir "$work/shared"
for library in "$work/local/lib/"*acars*; do
    mv "$library" "$work/shared/"
done
cp "$work/acars/libacars/libacars-2.a" "$work/local/lib/"
PKG_CONFIG_PATH="$work/local/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}" \
cmake -S "$work/dumpvdl2-2.7.0" -B "$work/vdl2" -DCMAKE_BUILD_TYPE=Release \
    -DRTLSDR=OFF -DMIRISDR=OFF -DSDRPLAY=OFF -DSDRPLAY3=OFF -DSOAPYSDR=OFF \
    -DETSY_STATSD=OFF -DSQLITE=OFF -DZMQ=OFF -DRAW_BINARY_FORMAT=OFF
cmake --build "$work/vdl2" --parallel 4
cp "$work/vdl2/src/dumpvdl2" "$target/dumpvdl2"
