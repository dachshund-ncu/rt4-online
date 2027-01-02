# Punkt odniesienia ZIP

**Największa zwłoka przy budowie wynika z odczytu FITS.** Przy pojedynczym dodaniu przygotowanie kompletnego ZIP zajęło 2,35 s z 15,12 s, a raport MOLECULE 7,42 s. Przy niezmienionym drzewie publikacja kosztowała zero. Najbardziej obiecujące zastosowania SQLite to wyeliminowanie pełnego odczytu katalogu po zmianie, wyszukiwanie kandydatów do importu i zapis zmienionych wierszy. Zysk pozostaje hipotezą do pomiaru w B.

## Materiał i warunki

2 stycznia 2027, [4a7df44](https://github.com/dachshund-ncu/rt4-online/tree/4a7df4471be7144893a5e8f0a8392f9b97d2bf26), RT4 Online 0.5.7, SALSA `a5fe46c17f13f18e5b0d0da926eb61cda0c31169` z uv.lock, Python 3.13.18, fitsio 1.4.2, Astropy 8.0.1, NumPy 2.5.1. Fedora 44, Linux 7.3.11, i5-11400F, ok. 31 GiB RAM, lokalny NVMe z Btrfs, Firefox 162.0.2 headless. Jeden wątek OpenBLAS. Dwie kolejne niezależne kopie pełnego lokalnego drzewa. Bez czyszczenia systemowego cache, kopiowanie przed pomiarem. Wyniki opisują tę maszynę, nie wdrożenie.

Pełny skan wykrył **74 255 FITS, 426 zbiorów, 73 996 członków przed wykluczeniami, 259 plików w ocenie i 152 listy**. Liczby zgadzają się co do skali z [#79](https://github.com/dachshund-ncu/rt4-docs/issues/79). Nie dowodzą identyczności inwentarzy. W obu próbach zmiany i importy są **syntetyczne na rzeczywistej kopii**. Oryginały wejściowe pozostały poza operacjami zapisu. Brak danych obserwacyjnych w wynikach.

[Drugi przebieg, pełny JSONL](results/zip.jsonl) jest podstawą tabel. [Pierwszy przebieg](results/zip-first.jsonl) obejmował wspólne przypadki serwerowe, bez Apply, z pominięciem Firefox z powodu blokady loopback. W drugim dodano Apply oraz udany pomiar Firefox. Pierwsza budowa trwała 232,341 s, w tym 214,498 s odczytu FITS, start 2,244 s, bez zmian 5,615 s, dodanie 14,965 s i Open 6,092 s. Nie uśredniamy różnych warunków. Dwie obserwacje nie wystarczają do przedziału ufności.

## Wyniki serwerowe

Czas ścienny w s, maksymalny RSS procesu w MiB. Pozostałe kolumny w bajtach. Każdy wiersz ma własny proces. `wchar` to różnica licznika logicznych zapisów, `write_bytes` to naliczone procesowi zapisy warstwy składowania z `/proc/self/io`. Oba obejmują całą operację, w tym pliki robocze, logi i raporty. Nie mierzą zużycia nośnika. Zapis tymczasowy w tmpfs może dać zero w drugiej kolumnie I/O.

| Przypadek | s | RSS | index.zip po | wchar | write_bytes |
|---|---:|---:|---:|---:|---:|
| Pierwsza budowa | 211,407 | 609,4 | 20 352 887 | 2 076 147 893 | 2 282 373 120 |
| Start z indeksem i GET / | 2,180 | 232,8 | 20 352 887 | 4 | 49 152 |
| Refresh bez zmian | 5,451 | 545,3 | 20 352 887 | 1 815 | 90 112 |
| Open G107 | 5,830 | 463,7 | 20 352 887 | 93 623 040 | 0 |
| Dodanie 1 FITS | 15,121 | 657,3 | 20 353 629 | 151 175 618 | 152 023 040 |
| Zmiana 1 FITS | 14,882 | 657,0 | 20 353 621 | 151 175 611 | 152 170 496 |
| Zmiana listy + refresh | 14,831 | 655,0 | 20 353 615 | 151 149 683 | 152 010 752 |
| Zmiana YAML | 15,035 | 655,1 | 20 353 355 | 151 149 422 | 152 186 880 |
| Import 10 FITS | 13,956 | 895,6 | 20 355 486 | 21 456 009 | 23 519 232 |
| Podmiana 1 produktu | 14,844 | 891,7 | 20 355 538 | 20 537 807 | 21 303 296 |
| Refresh z czytelnikiem | 14,861 | 756,1 | 20 355 790 | 151 196 959 | 152 190 976 |
| Zapis flagi przez Apply | 0,647 | 363,3 | 20 355 969 | 20 405 951 | 20 971 520 |

### Etapy w sekundach

| Operacja | walk | karty | odczyt FITS live | klasyfikacja i grupy | listy | MOLECULE | przygotowanie ZIP | commit ZIP |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Budowa | 0,952 | 28,358 | 194,988 | 0,379 | 1,499 | 7,318 | 2,172 | 0,0016 |
| Bez zmian | 0,512 | — | — | 0,351 | 1,496 | 0,801 | 0 | 0 |
| Dodanie | 0,512 | 0,0004 | 0,0035 | 0,350 | 1,520 | 7,418 | 2,350 | 0,0218 |
| Zmiana FITS | 0,513 | 0,0004 | 0,0034 | 0,350 | 1,457 | 7,286 | 2,307 | 0,0096 |
| Zmiana listy | 0,509 | — | — | 0,349 | 1,484 | 7,205 | 2,324 | 0,0098 |
| YAML | 0,510 | — | — | 0,358 | 1,484 | 7,419 | 2,326 | 0,0021 |
| Import | 0,782 | 0,0074 | 0,0331 | 0,749 | 2,954 | — | 2,520 | 0,0183 |
| Podmiana | 0,825 | 0,0008 | 0,0029 | 0,737 | 2,952 | — | 2,098 | 0,0183 |
| Współbieżność | 0,539 | 0,0004 | 0,0035 | 0,658 | 1,478 | 7,412 | 2,039 | 0,0200 |
| Apply | — | — | — | — | — | — | 0,541 | 0,0017 |

**Nie sumować kolumn.** Kreska oznacza brak wywołania danej sondy. `walk` to czas przesuwania zewnętrznego generatora również w kontrolach wejść, bez pracy konsumenta pomiędzy yield. Dodatkowe stat, koszt budowy map i kontroli pokrycia mieszczą się w szerszych pomiarach. `scan` w JSON obejmuje główny przebieg, `verify` weryfikację przed publikacją. Osobny walk w audycie jest częścią czasu MOLECULE. `read_cards` mierzy wybór kart fitsio, zawiera się w `read_observation` wraz z innymi pracami odczytu. Pełny odczyt live obejmuje staging, hasze, SALSĘ i walidację. Dla uploadu karty obejmują też osobny dekoder stagingu (import 0,0333 s, replacement 0,0039 s).

`group_observations` konsumuje leniwą klasyfikację i sortuje, `live_flags` kojarzy listy. `stage_zip` to cała funkcja publish lub stage_index wraz z walidacją, budową JSON, kompresją, zapisem i synchronizacją pliku. To górna granica kosztu serializacji, bez skanu i raportu. `commit_zip` mierzy replace oraz kolejny fsync katalogu. Dekompresja cache i jego parsowanie bez zmian trwały odpowiednio 0,090 i 0,608 s. Główny skan trwał 3,744 s. Ponownie użyto wszystkich 74 255 wpisów i zweryfikowano istniejący raport. Historyczny koszt ponownego audytu ok. 17,8 s nie jest stałą dla obecnej wersji.

### Odczyty i przypadki zapisu

- Start mierzy zintegrowane `create_app` z istniejącym ZIP i pierwszy GET / w kliencie Flask. Fabryka 1,962 s, w tym `_read_generation` 1,885 s. HTML 1 508 154 B. Nie obejmuje importów interpretera, uruchomienia serwera ani przygotowania astronomii. Pilot przed serwerem wykonuje też refresh, zmierzony osobno.
- Open obejmuje rzeczywisty POST z sesją po wczytaniu katalogu. Dwa ID G107 M, CH3OH 6668, 3612 oryginałów, 3611 aktywnych po wykluczeniu. `select_archive` 0,00847 s. Pozostały czas obejmuje weryfikację bajtów, ładowanie widm i przyjęcie rewizji, bez renderowania RT4B.
- W Firefox użyto lokalnej strony wygenerowanej z końcowego katalogu i opakowanych skryptów. Mediana wyszukania (naprzemiennie `cepa` i pusty filtr) **7,80 ms**, p95 **9,05 ms**. Przełączenie pierwszego aliasu OBJECT w grupie wieloetykietowej **0,05 ms** dla mediany i p95. Sprawdzono zmianę licznika i powrót. Dziesięć średnich z bloków po 20 zdarzeń na rodzaj, zegar `performance.now`, bez czasu uruchomienia, transportu i oczekiwania na następne odmalowanie. Małe liczby ogranicza rozdzielczość zegara. `ru_maxrss` potomka 401 904 KiB obejmuje uruchomienie przeglądarki, nie sumuje procesów. Wyszukiwanie i filtr nie zapisują indeksu, nie przypisujemy im I/O profilu.
- Wątek czytelnika pobierał `snapshot(versioned=True)` co najmniej 20 ms po poprzednim odczycie do pierwszej nowej generacji. 210 próbek, p50 0,432 ms, p95 15,355 ms, p99 26,470 ms. **Pierwszy odczyt po zmianie 1364,899 ms** (maksimum), z czego 1364,852 ms to załadowanie generacji. Sprawdzono ciąg wersji stara → nowa. To opóźnienie metody w jednym procesie z GIL, nie HTTP ani test dużego obciążenia. Nie dowodzi braku wszystkich wyścigów.
- Przed refresh dodano kopię pliku z sample_data ze sztucznym czasem i zmienioną próbką. Kolejno zmieniono VERSION, dodano jeden wpis do listy, rozszerzono górną granicę okna o 1 Hz wyłącznie w prywatnym YAML. Nowy digest, 0 nowych dekodowań i 1 publikacja. Przy Apply usunięto tylko sztuczne wykluczenie. Pomiar Apply obejmuje potwierdzenie po wcześniejszym otwarciu i edycji sesji.
- Import i podmiana przez klienta Flask mierzone od wysłania plików do wyniku po przeglądzie i potwierdzeniu, bez przygotowania syntetycznych bajtów i zakładania sesji. Samo potwierdzenie trwało 11,807 i 12,732 s. Dwa skany i jedna publikacja na operację. Dodatkowy syntetyczny FITS wywołał ostatni refresh z czytelnikiem. Nie uruchamiano zapisu na wejściowym drzewie.

## Odtworzenie

W katalogu repozytorium z testami użyć Pythona 3.13, Linuksa z `/proc` i lokalnym systemem plików obsługującym O_TMPFILE i linkowanie. Dla pełnej próby wskazać nieruchome, czytelne drzewo bez dowiązań w układzie pilota z Cep A. Przeznaczyć osobny prywatny katalog roboczy na pełną kopię oraz stan i zapas operacyjny. Każdy przebieg sam tworzy i usuwa podkatalog. Wyjście i ewentualne błędy trzymać prywatnie, udostępniać wyłącznie sprawdzony JSONL. Nie podawać działającego stanu jako katalogu roboczego. Przed ostatnim poleceniem ustawić zmienne READ_ONLY_INPUT i PRIVATE_LOCAL_SCRATCH na rozłączne istniejące katalogi poza checkoutem. Podczas lokalnych prób prywatny katalog tymczasowy na NVMe mieścił się w ignorowanym środowisku roboczym, poza drzewem danych i stanem pilota.

```bash
umask 077
export OPENBLAS_NUM_THREADS=1
uv sync --locked --python 3.13
D=docs/rt4-078
uv run --locked python "$D/benchmarks/validate.py" > /tmp/rt4-078-plans.json
uv run --locked python "$D/benchmarks/zip_baseline.py" --scratch /tmp
uv run --locked python "$D/benchmarks/zip_baseline.py" \
  --archive "$READ_ONLY_INPUT" --scratch "$PRIVATE_LOCAL_SCRATCH" --browser \
  > "$PRIVATE_LOCAL_SCRATCH/zip.jsonl"
```

Próba bez `--archive` używa pięciu plików z sample_data i w razie braku G107 otwiera Cep A. To kontrola działania, nie zastępuje powyższych pomiarów. Opcjonalny Firefox wymaga lokalnego gniazda Marionette. Przy braku uprawnień wynik `skipped` nie stanowi pomiaru. Przerwanie przebiegu oznacza odrzucenie częściowych wyników. [Sondy](benchmarks/metrics.py) są tymczasowe w procesach potomnych. Nie zmieniają źródeł aplikacji.

W B zamrozić ten sam inwentarz i ten sam ciąg zmian, porównać obie ścieżki na tej samej kopii po odtworzeniu punktu początkowego. Oddzielić zimny i ciepły cache, losować kolejność, wykonać powtórzenia i podać rozrzut. Doliczyć WAL, checkpoint, bazę i wszystkie obrazy robocze do kosztów SQLite. Porównać też sam refresh bez audytu, z weryfikacją i wymuszonym przeliczeniem raportu. Bez zgodności wyników naukowych porównanie czasów nie uzasadnia aktywacji.
