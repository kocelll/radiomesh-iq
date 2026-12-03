VDL2 w RadioMesh IQ

Odbiornik otwiera RadioMesh IQ. dumpvdl2 pracuje jako osobny proces,
odczytuje I/Q ze standardowego wejścia i wypisuje zdekodowany JSON.

dumpvdl2 2.7.0 — GPL-3.0-or-later
https://github.com/szpajder/dumpvdl2/tree/v2.7.0
libacars 2.2.1 — MIT
https://github.com/szpajder/libacars/tree/v2.2.1
Dokładne archiwa obu projektów i teksty licencji są obok tej instrukcji.

Linux i macOS
Potrzebujesz kompilatora C, CMake, pkg-config i nagłówków GLib.
Ubuntu: sudo apt install build-essential cmake pkg-config libglib2.0-dev
macOS: brew install cmake pkgconf glib
Z katalogu RadioMesh-IQ uruchom:
  sh apps/meshcore-iq/vdl2-helper/build.sh
Wynik trafia do vdl2-helper/bin. Możesz wskazać inną kompilację przez
RADIOMESH_DUMPVDL2 lub zainstalować dumpvdl2 dostępny w PATH.

Windows x64
Gotowy dumpvdl2.exe i potrzebne DLL są w katalogu vdl2 obok RadioMesh-IQ.exe.
Do ponownej budowy użyj build-windows.ps1 z MinGW-w64 GCC 13.1.0
(x86-64, posix, SEH, MSVCRT, mingw-w64 11), CMake, Ninja i Pythona 3.
Parametr -Ucrt64 wskazuje prefiks pakietów MSYS2 UCRT64 z glib2 2.90.1-1,
pcre2 10.49-1, gettext-runtime 1.0-1, libiconv 1.19-1 i pkgconf.
W -Work wskaż pusty katalog roboczy. Wynik będzie w jego podkatalogu bin.
prepare-windows.py zawiera zmiany dla Windows, w tym binarny stdin,
zamienniki wywołań POSIX oraz wyłączenie wyjścia UDP w tym buildzie.
Źródła i licencje dołączonych bibliotek wykonawczych są w katalogu vdl2
w paczce Windows. GLib, libintl i libiconv są ładowane dynamicznie.
