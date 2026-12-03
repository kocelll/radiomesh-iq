#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
PYTHON="${RADIOMESH_PYTHON:-python3}"
if [ ! -x .venv-radiomesh/bin/python ]; then
    "$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' || { echo 'Wymagany Python 3.11 lub nowszy. Zobacz PLATFORMY.md.'; exit 1; }
    "$PYTHON" -c 'import tkinter' || { echo 'Brak Tk dla tego Pythona. Zobacz PLATFORMY.md.'; exit 1; }
    "$PYTHON" -m venv .venv-radiomesh
fi
if [ ! -f .venv-radiomesh/requirements-installed.txt ] || ! cmp -s apps/meshcore-iq/requirements.txt .venv-radiomesh/requirements-installed.txt; then
    .venv-radiomesh/bin/python -m pip install -r apps/meshcore-iq/requirements.txt
    cp apps/meshcore-iq/requirements.txt .venv-radiomesh/requirements-installed.txt
fi
case "$(uname -s)" in Darwin) extension=dylib ;; *) extension=so ;; esac
if [ ! -f "apps/meshcore-iq/radiomesh_lora_dsp.$extension" ] ||
   [ ! -f "apps/meshcore-iq/native-protocols/radiomesh_mesh_protocols.$extension" ]; then
    sh apps/meshcore-iq/build-native.sh || { echo 'Budowa dekodera nie powiodła się. Sprawdź CMake, Qt 6 i OpenSSL według INSTRUKCJA.txt.'; exit 1; }
fi
if [ ! -x apps/meshcore-iq/ft8/decode_ft8 ]; then
    .venv-radiomesh/bin/python apps/meshcore-iq/build_ft8.py
fi
if [ -z "${RADIOMESH_OLIVIA_DECODER:-}" ] && [ ! -x apps/meshcore-iq/olivia/radiomesh-olivia ]; then
    mkdir -p apps/meshcore-iq/olivia
    if cmake -S apps/meshcore-iq/olivia-helper -B .build-radiomesh-olivia -DCMAKE_BUILD_TYPE=Release &&
       cmake --build .build-radiomesh-olivia --config Release; then
        cp .build-radiomesh-olivia/radiomesh-olivia apps/meshcore-iq/olivia/
    else
        echo 'Nie zbudowano dekodera Olivii. Szczegóły w olivia-helper/README.txt.' >&2
    fi
fi
if [ -z "${RADIOMESH_WSPRD:-}" ] && [ ! -x apps/meshcore-iq/wspr/wsprd ]; then
    if cmake -S apps/meshcore-iq/wspr-helper -B .build-radiomesh-wspr -DCMAKE_BUILD_TYPE=Release &&
       cmake --build .build-radiomesh-wspr --config Release --target wsprd &&
       cmake --install .build-radiomesh-wspr --config Release --prefix "$PWD/apps/meshcore-iq/wspr" --component decoder; then
        :
    else
        echo 'Nie zbudowano dekodera WSPR. Sprawdź gfortran według INSTRUKCJA.txt.' >&2
    fi
fi
exec .venv-radiomesh/bin/python apps/meshcore-iq/app.py
