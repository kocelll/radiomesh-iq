# RadioMesh IQ v46.1 UX37 Open Source

RadioMesh IQ odbiera MeshCore, Meshtastic i APRS z radia SDR lub nagrania I/Q.
Pozostałe moduły obejmują CW, RTTY, FT8, skaner KF/VHF/UHF i mapę lotnictwa.

Windows x64 uruchamia się z `RadioMesh-IQ.exe`. Paczki Linux i macOS
zawierają kod oraz skrypty budujące dekodery na komputerze użytkownika.
Polecenia instalacji i budowy są w `PLATFORMY.md`, a pełna instrukcja
obsługi w `INSTRUKCJA-PELNA-v46.1.txt` w głównym katalogu paczki.

Moduły LoRa `radiomesh_lora_dsp` i `radiomesh_mesh_protocols` są budowane
z katalogu `native-src`. Pierwszy odczytuje ramki z próbek radiowych,
a drugi interpretuje pakiety MeshCore i Meshtastic. Aplikacja korzysta
z obu przez osobny proces dekodera.

Kod RadioMesh IQ jest na licencji MIT. Warunki dla bibliotek, map i
pozostałych źródeł danych są w `LICENCJE.txt`.
