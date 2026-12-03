Pomocnik odbiorczy JS8 Normal

RadioMesh IQ uruchamia radiomesh-js8 jako osobny proces. Pomocnik
korzysta z kodu JS8Call na licencji GPL-3.0-or-later. Źródła:
https://github.com/js8call/js8call/tree/a7ff1be0b389d287fdc56e2ea0d06962aa68127d

Windows
W gotowej paczce zachowaj katalog js8 obok RadioMesh-IQ.exe.

Linux i macOS
Do budowy potrzebujesz CMake, kompilatora C++20, Qt 6 Core, Boost 1.77+
i FFTW z biblioteką pojedynczej precyzji (fftw3f).
Rozpakuj źródła JS8Call do katalogu js8call-source. Następnie z głównego
katalogu rozpakowanej paczki RadioMesh IQ wykonaj:

  cmake -S apps/meshcore-iq/js8-helper -B js8-build -DJS8CALL_SOURCE="$PWD/js8call-source" -DCMAKE_BUILD_TYPE=Release
  cmake --build js8-build --config Release
  mkdir -p apps/meshcore-iq/js8
  cp js8-build/radiomesh-js8 apps/meshcore-iq/js8/

Jeśli CMake nie znajduje bibliotek, wskaż ich prefiks przez
CMAKE_PREFIX_PATH albo ustaw FFTW_INCLUDE_DIR i FFTW_LIBRARY w CMake.
Możesz też wskazać gotowy program przez RADIOMESH_JS8_DECODER.

Biblioteki w pomocniku Windows: Qt Core 6.8.3, FFTW 3.3.11 z pakietu
WSJT-X 3.0.2 oraz biblioteki kompilatora MinGW GCC 13.1. Kod JS8Call
i pliki budowy są dostępne w JS8-KOD-ZRODLOWY.zip.
https://download.qt.io/archive/qt/6.8/6.8.3/submodules/
https://github.com/FFTW/fftw3
https://github.com/WSJTX/wsjtx/releases/tag/v3.0.2
https://gcc.gnu.org/releases.html
