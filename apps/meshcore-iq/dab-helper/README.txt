DAB+ w RadioMesh IQ

Radio cyfrowe DAB+ (pasmo III, 174–240 MHz) dekoduje welle-cli z projektu
welle.io. welle-cli działa jako osobny program: RadioMesh IQ uruchamia
rtl_sdr (sterownik RTL-SDR Blog V4), a 8-bitowe próbki I/Q płyną potokiem
do welle-cli. welle-cli odpowiada tylko lokalnie (127.0.0.1): lista stacji,
tekst DLS, slajdy i jakość sygnału oraz dźwięk PCM wybranej stacji.

welle.io 2.7 — GPL-2.0-or-later
https://github.com/AlbrechtL/welle.io/tree/v2.7
FAAD2 2.11.4 (dekoder AAC dla DAB+) — GPL-2.0-or-later
mpg123 1.33.7 (dekoder MP2 dla DAB) — LGPL-2.1
LAME 4.0 (wymagany do zbudowania welle-cli) — LGPL-2.0-or-later
Biblioteki pochodzą z pakietów MSYS2 mingw64. Dokładne źródła welle.io,
pakietów źródłowych MSYS2 i skrypty budowy są w katalogu sources.

Zmiany RadioMesh w welle.io (prepare-dab.py):
- wejście „-f -” czyta I/Q ze standardowego wejścia (tryb binarny),
- wyjście „-O pcm”: /stream/<SId> wysyła nagłówek WAV i 16-bitowy PCM,
- welle-cli bez interfejsu Qt (bez -municode), z biblioteką ws2_32.

Windows x64
welle-cli.exe i biblioteki DLL są w katalogu dab obok RadioMesh-IQ.exe.
Ponowna budowa: MinGW-w64 GCC 13.1 (x86-64, posix, SEH, MSVCRT), CMake, Ninja
i Python 3:
  python build_windows.py <katalog roboczy> <MinGW> <prefiks MSYS2 mingw64>
Wynik jest w <katalog roboczy>/bin.

Linux i macOS
Zainstaluj welle.io z repozytorium systemu (np. sudo apt install welle.io,
brew install welle.io) albo wskaż program w RADIOMESH_WELLE_CLI. Wbudowane
wyjście „-O pcm” jest tylko w wersji z łatkami RadioMesh: zbuduj welle-cli
z welle.io-2.7.tar.gz po uruchomieniu prepare-dab.py na rozpakowanych źródłach.
