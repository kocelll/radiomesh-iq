# RadioMesh IQ

Program do odbioru sieci MeshCore, Meshtastic, MeshCom i APRS przez odbiornik SDR
(RTL-SDR, Malahit, SDRplay) albo z nagrania I/Q. Oprócz sieci mesh ma okno „Radio”
(KF / VHF / UHF z bandplanem IARU R1, katalog stacji, DAB+, NDB, odsłuch z DSP),
dekodery CW, RTTY, FT8, FT4, JS8, WSPR, PSK31, Olivia i MFSK16, SSTV i WEFAX
oraz mapę ruchu lotniczego. Program tylko odbiera, niczego nie nadaje.

Projekt rozwija [RadioMesh.pl](https://radiomesh.pl).

## Pobieranie

Gotowe paczki są w zakładce [Releases](https://github.com/kocelll/radiomesh-iq/releases/latest):

- **Windows x64**: ZIP z jednym plikiem `RadioMesh-IQ.exe` (Python jest wbudowany).
  Do RTL-SDR potrzebny jest sterownik WinUSB.
- **Linux** i **macOS**: paczki źródłowe ze skryptem uruchamiania
  (`Uruchom-Linux.sh`, `Uruchom-macOS.command`). Wymagania są w `apps/meshcore-iq/PLATFORMY.md`.
- Krótka i pełna instrukcja (TXT) oraz `SHA256SUMS.txt`.

Od wydania UX53-r39 program raz dziennie sprawdza tutaj, czy jest nowsza wersja,
i pokazuje pasek z przyciskiem „Pobierz”. Niczego nie pobiera ani nie instaluje sam.
Sprawdzanie wyłączysz w menu „Więcej ▾”.

## Kod

Kod aplikacji jest w `apps/meshcore-iq` (Python + moduły C++ w `native-src`).
Archiwa źródłowe zewnętrznych programów na licencji GPL (WSJT-X/wsprd, FFTW, dumpvdl2,
libacars, welle.io) nie są trzymane w tym repozytorium. Są w paczkach źródłowych
każdego wydania (Linux, macOS) obok skryptów budowania.

## Licencja

Kod RadioMesh IQ: MIT (`LICENSE.txt`). Warunki bibliotek, map i źródeł danych
oraz osobnych programów pomocniczych są w `LICENCJE.txt`.
