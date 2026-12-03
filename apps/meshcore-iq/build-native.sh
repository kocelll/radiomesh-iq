#!/bin/sh
# Build the LoRa and mesh libraries with the system toolchain.
set -eu
cd "$(dirname "$0")"
source=native-src
if [ ! -f "$source/CMakeLists.txt" ]; then source=../meshcore-iq-cpp; fi
cmake -S "$source" -B native-build -DRADIOMESH_DSP_ONLY=OFF -DRADIOMESH_PROTOCOLS_ONLY=ON -DRADIOMESH_GUI=OFF -DCMAKE_BUILD_TYPE=Release ${RADIOMESH_CMAKE_PREFIX_PATH:+"-DCMAKE_PREFIX_PATH=$RADIOMESH_CMAKE_PREFIX_PATH"}
cmake --build native-build --target radiomesh_lora_dsp radiomesh_mesh_protocols --config Release -j 2
case "$(uname -s)" in
  Darwin) extension=dylib ;;
  *) extension=so ;;
esac
mkdir -p native-protocols
cp "native-build/radiomesh_lora_dsp.$extension" .
cp "native-build/radiomesh_mesh_protocols.$extension" native-protocols/
