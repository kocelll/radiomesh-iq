RadioMesh IQ v46.1 beta UX52 Open Source — wydanie UX52-r28

Windows x64
Rozpakuj paczkę i uruchom RadioMesh-IQ.exe. Kod źródłowy jest w KOD-ZRODLOWY.zip.
Do odbioru RTL-SDR potrzebny jest sterownik WinUSB dla właściwego interfejsu tunera.

Uruchomienie z kodu źródłowego w Windows
W PowerShell rozpakuj KOD-ZRODLOWY.zip i przejdź do katalogu RadioMesh-IQ.
Zainstaluj Python x64 z Tk, CMake i Qt 6.5+ z kompilatorem zgodnym z Qt.
Ustaw ścieżkę do Qt w CMAKE_PREFIX_PATH i dodaj bin Qt oraz kompilatora do PATH.
Z terminala tego kompilatora wykonaj:
  python -m venv .venv-radiomesh
  .venv-radiomesh\Scripts\python.exe -m pip install -r apps/meshcore-iq/requirements.txt
  cmake -S apps/meshcore-iq/native-src -B native-build -DRADIOMESH_PROTOCOLS_ONLY=ON -DRADIOMESH_GUI=OFF -DCMAKE_BUILD_TYPE=Release
  cmake --build native-build --config Release --target radiomesh_lora_dsp radiomesh_mesh_protocols
Skopiuj radiomesh_lora_dsp.dll z katalogu wynikowego CMake do apps/meshcore-iq,
a radiomesh_mesh_protocols.dll i wymagane biblioteki Qt oraz kompilatora
do apps/meshcore-iq/native-protocols. Dla lokalnego RTL-SDR ustaw
RADIOMESH_RTL_SDR na pełną ścieżkę rtl_sdr.exe z obsługą V4.
Jeśli budujesz odbiór FT8, użyj CMake lub kompilatora C do zbudowania
ft8/source/demo/decode_ft8.c razem ze źródłami ft8, fft i common.
Ustaw RADIOMESH_FT8_DECODER na pełną ścieżkę wynikowego programu.
Budowę pomocnika Olivia dla Windows opisuje apps/meshcore-iq/olivia-helper/README.txt.
Uruchom aplikację:
  .venv-radiomesh\Scripts\python.exe apps/meshcore-iq/app.py

Linux
Rozpakuj paczkę. Potrzebujesz Pythona 3.11 lub nowszego z Tk, PortAudio,
kompilatora C++20, CMake 3.21 lub nowszego, Qt Core 6.5 lub nowszego
i nagłówków OpenSSL. Przykład dla nowszego Ubuntu:
  sudo apt install python3 python3-venv python3-tk libportaudio2 rtl-sdr build-essential gfortran cmake qt6-base-dev libssl-dev
W katalogu RadioMesh-IQ uruchom:
  sh Uruchom-Linux.sh

macOS
Zainstaluj narzędzia Xcode i pakiety Homebrew:
  xcode-select --install
  brew install python@3.12 python-tk@3.12 portaudio librtlsdr gcc cmake qtbase openssl@3
W katalogu RadioMesh-IQ uruchom:
  RADIOMESH_PYTHON=python3.12 RADIOMESH_CMAKE_PREFIX_PATH="$(brew --prefix qtbase);$(brew --prefix openssl@3)" sh Uruchom-macOS.command

Przy pierwszym starcie skrypt pobierze biblioteki Pythona i lokalnie
zbuduje dekodery LoRa C++, FT8, WSPR i pomocnika Olivia. Jeśli masz kilka kompilatorów Fortran, ustaw FC na właściwy plik gfortran. Samą bibliotekę C++ możesz przebudować
poleceniem sh apps/meshcore-iq/build-native.sh. Wymagania dla RTL-SDR
V4 i SDRplay są opisane w pełnej instrukcji.

Pełna instrukcja obsługi jest w INSTRUKCJA-PELNA-v46.1.txt.
Odbiór naprzemienny na RTL-SDR V4 jest opisany w sekcji 3.1.
Licencje składników opisuje LICENCJE.txt.

Dla trybu VDL2 na Linux i macOS doinstaluj GLib i pkg-config
(Ubuntu: libglib2.0-dev pkg-config, macOS: brew install glib pkgconf).
Zbuduj dumpvdl2 z dołączonych źródeł:
  sh apps/meshcore-iq/vdl2-helper/build.sh
