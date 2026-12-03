Dekoder odbiorczy Olivia MFSK (GPL-3.0-or-later)

Silnik Pawła Jałochy (SP9VRC), wydzielony z fldigi przez Jeffa Francisa (N0GQ).
Źródło: https://github.com/jfrancis42/olivia-modem/tree/cb5abba
Kopia źródeł jest w upstream. Zmiany RadioMesh IQ umożliwiają podanie
częstotliwości środka audio, wiążą estymatę szumu z wybranym punktem
synchronizacji i sprawdzają jakość bloku przed wypisaniem znaków.
Tekst licencji znajduje się w COPYING.

Budowa z głównego katalogu RadioMesh IQ:
  cmake -S apps/meshcore-iq/olivia-helper -B olivia-build -DCMAKE_BUILD_TYPE=Release
  cmake --build olivia-build --config Release

Wersję źródłową uruchom po skopiowaniu radiomesh-olivia (w Windows pliku
radiomesh-olivia.exe) do apps/meshcore-iq/olivia. Można też wskazać pełną
ścieżkę do pliku w zmiennej RADIOMESH_OLIVIA_DECODER. Skrypty startowe
Linuxa i macOS budują ten program przy pierwszym uruchomieniu.

Protokół procesu: argumenty to liczba tonów, pasmo i środek audio w Hz.
Wejście PCM16 LE, mono 8000 Hz, blok 800 próbek. Każdy blok daje jeden
wiersz tekstu ASCII zakodowanego w hex. EOF opróżnia bufor dekodera.
