Dekoder WSPR dla RadioMesh IQ

wsprd pochodzi z WSJT-X 3.0.2. RadioMesh IQ uruchamia go jako osobny
proces. Dekoder zawiera FFTW 3.3.10 połączone statycznie. Licencje
i autorzy są w plikach COPYING, COPYING-FFTW oraz AUTHORS.

Odpowiadające źródła są w katalogu apps/meshcore-iq/wspr-helper.
W wydaniu Windows ten katalog znajduje się w KOD-ZRODLOWY.zip.
Zawiera oryginalne archiwa źródeł oraz CMakeLists.txt użyty do budowy.

Źródła i sumy SHA-256
https://github.com/WSJTX/wsjtx/releases/download/v3.0.2/wsjtx-3.0.2-src.tar.gz
574aee4a36c58c4dfeda4f2d659e74542212d4d9c25bfc040feba47c9f2b15d7
https://www.fftw.org/fftw-3.3.10.tar.gz
56c932549852cddcfafdab3820b0200c7742675be92179e59e6215b340e26467

Budowa wymaga CMake 3.21+, kompilatora C i gfortran. Wydanie Windows
zbudowano narzędziami MinGW-w64 GCC i GNU Fortran 13.1 z generatorem Ninja.
Na Windows użyj terminala z MinGW-w64 w PATH i dodaj -G Ninja do konfiguracji.
Polecenia z katalogu RadioMesh-IQ:

  cmake -S apps/meshcore-iq/wspr-helper -B build-wspr -DCMAKE_BUILD_TYPE=Release
  cmake --build build-wspr --config Release --target wsprd
  cmake --install build-wspr --config Release --prefix apps/meshcore-iq/wspr --component decoder

W wydaniu Windows pozostaw katalog wspr obok RadioMesh-IQ.exe.
W wydaniach Linux i macOS skrypt uruchamiający buduje dekoder przy pierwszym starcie.
