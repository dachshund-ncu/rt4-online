# Model relacyjny indeksu

[Wspólny DDL](schema.sql) · [Pierwszy schemat shadow](b2.md) · [Rozszerzenie v2](../../src/rt4_online/archive_schema_v2.sql) · [Zapytania z parametrami](queries.sql) · [Wyniki i pełne plany](results/queries.json) · [Uruchomienie](README.md#granice-weryfikacji)

Prototyp działa w pustej bazie przez standardowy `sqlite3`. Nie czyta pilota ani FITS. Wybieramy SQL z parametrami, bez ORM, serwera i zewnętrznych rozszerzeń. Wymagamy obsługi tabel `STRICT` i funkcji JSON. Przed B sprawdzić te możliwości na docelowej bibliotece. Kontrola transakcji, `Connection.backup` i plany są dostępne w bibliotece standardowej. Koszt to ręczne odwzorowanie wyników i jawna obsługa wersji bibliotek systemowych.

```mermaid
erDiagram
    REGISTRY ||--o| GENERATION : "aktywny dokument"
    OBSERVATORY ||--o{ TELESCOPE : "miejsce"
    TELESCOPE ||--o{ RECEIVER : "konfiguracje"
    BAND o|--o{ RECEIVER : "pasmo"
    TELESCOPE ||--o{ OBSERVATION : "tożsamość"
    RECEIVER o|--o{ OBSERVATION : "sprzęt"
    PROJECT o|--o{ OBSERVATION : "program"
    TEAM o|--o{ OBSERVATION : "pochodzenie"
    PRODUCT ||--o{ ALIAS : "nazwy dostępne z wersją"
    SOURCE o|--o{ OBSERVATION : "potwierdzenie"
    OBSERVATION ||--o{ PRODUCT : "wersje redukcji"
    PRODUCT o|--o{ PRODUCT : "supersedes"
    OBSERVATION ||--o{ APPROVED_PRODUCT : "do dwóch katalogów"
    PRODUCT ||--o{ APPROVED_PRODUCT : "ta sama obserwacja"
    PRODUCT ||--o| REDUCTION : "dowód pochodzenia"
    PRODUCT ||--o| PRODUCT_LOCATION : "zweryfikowana kopia"
    DATASET ||--o{ PRODUCT_LOCATION : "zakres udostępnienia"
    MEMBERSHIP o|--o| PRODUCT_LOCATION : "aktywna ścieżka"
    PRODUCT o|--o{ PHYSICAL_FILE : "bieżące kopie"
    BAND ||--o{ TRANSITION : "katalog"
    TRANSITION o|--o{ PHYSICAL_FILE : "klasyfikacja"
    BAND ||--o{ DATASET : "filtr"
    TRANSITION ||--o{ DATASET : "linia"
    DATASET ||--o{ MEMBERSHIP : "skład"
    PHYSICAL_FILE ||--o| MEMBERSHIP : "ścieżka"
    DATASET ||--o| DATASET_FLAG : "zakres"
    FLAG_LIST ||--o{ DATASET_FLAG : "wspólna lista"
    FLAG_LIST ||--o{ FLAG_RECORD : "kolejność"
    GENERATION ||..o{ FINDING : "bieżący raport"
    OBSERVATION {
        text obs_id PK
        text telescope_id FK
        text provider_key
        real mjd_utc
    }
    PRODUCT {
        text product_id PK
        text obs_id FK
        text version_key
        text sha256
    }
    APPROVED_PRODUCT {
        text obs_id PK, FK
        text catalogue PK
        text product_id FK
        text decision_ref
    }
    PRODUCT_LOCATION {
        text product_id PK, FK
        text dataset_id FK
        text live_path FK
        text history_ref
        text status
        real history_mjd_utc
        text history_basename
    }
    PHYSICAL_FILE {
        text path PK
        text product_id FK
        text sha256
        text fits_object
        real freq_hz
    }
    MEMBERSHIP {
        text dataset_id PK, FK
        real mjd_utc PK
        text path PK, FK
    }
```

## Zastosowanie w B3

[Budowa i kontrola](b3.md) używają niezmienionego schematu v1. Wiersze `member` odtwarzają inwentarz bieżącego ZIP i maskę plików. `product_location` wskazuje kopie potwierdzone dla tego inwentarza. Budowa nie wypełnia `approved_product` na podstawie obecności pliku lub listy włączonych ID. Wersje bez manifestu redukcji pozostają bez rekordu `reduction`.

## Katalog w wersji 2

[B4.5](b4.5.md) rozszerza prywatny [DDL v1](../../src/rt4_online/archive_schema_v1.sql) o [krok v2](../../src/rt4_online/archive_schema_v2.sql). Model A i wyniki jego walidatora pozostają osobnym prototypem.

- `dataset_summary` to tabela STRICT. Jej jedyny klucz `dataset_id` jest zarazem FK do `dataset`. Po każdej budowie musi istnieć dokładnie jeden wiersz na opublikowany zbiór. Klucz zachowuje tożsamość aliasu i przejścia. Etykieta OBJECT, linia, katalog i pasmo pochodzą z `dataset`. Grupę tworzą katalog, pasmo i linia. Etykieta z ręcznego zatwierdzenia nie występuje w trybie live.
- Cztery liczniki INTEGER obejmują członków, wykluczenia fizycznych plików oraz różnice nazwy i MOLECULE. Pierwsze i ostatnie MJD UTC mają typ REAL. `first_utc` przechowuje oryginalną etykietę czasu B4. `upload_folder` zawiera wspólny względny folder albo folder pasma. `molecule` dopuszcza NULL.
- `details_json` to kanoniczny JSON zapisany jako TEXT przez [kodek](../../src/rt4_online/archive_summaries.py). Klucze są sortowane, bez dodatkowych odstępów, ze znakami spoza ASCII zapisanymi sekwencjami JSON. Wykluczone są NaN i nieskończoność. `dates` i `recent` to maksymalnie pięć MJD i odpowiadających im par UTC i basename w odwrotnej kolejności członków (MJD, ścieżka). Zachowujemy powtórzenia i precyzję liczb Pythona.
- `coordinates` zawiera pary złożone z czwórki [RA, DEC, układ, epoka układu] i dodatniej liczności w porządku pierwszej deklaracji. Każde pole może mieć wartość null. `archive_summary` liczy tę samą deklarację w obu HDU raz na obserwację. `frequencies_hz` zachowuje posortowane odrębne częstotliwości. `telescopes` i `instruments` zachowują kolejność pierwszych wystąpień. `aliases` i `catalogue_ids` zachowują tablice kontraktu B4, puste w obecnym indeksie live. Nie przechowujemy ponownie kart ani wszystkich dat.
- `dataset.summary_digest` to SHA-256 kanonicznej tablicy z wersją `catalogue-v1`, OBJECT, linią, katalogiem, pasmem i całym wierszem podsumowania w kolejności DDL. Skrót identyfikuje treść powiązaną z konkretnym ID, bez globalnego tokenu ani daty przebudowy. Jest kontrolą spójności wewnątrz zaufanej bazy. Niezależne przeliczenie wykrywa również błąd zapisany łącznie z poprawnym skrótem.

## B5.5 · format 3 w `generation.validation_json`

[Odświeżanie](b5.5.md) nadal używa DDL v2. W `inventory` każdy katalog pierwszego poziomu ma SHA-256 uporządkowanych nazw, rodzajów i odcisków. `devices` przechowuje urządzenia FITS, `versions` wiąże wykaz historii i pokwitowania. `incomplete` wymusza ponowienie prób bez SHA pliku. `counts`, `files`, `readable` i opcjonalne `review` oraz `issues` pozwalają podać stan wszystkich danych także przy lokalnej zmianie. `unlocated` przypisuje identyfikatory zgłoszeń bez ścieżki do katalogu albo do zakresu globalnego.

W `parts` każdy katalog ma skrót mapy tabel. W obrębie tabeli i katalogu pozostaje sortowanie skrótów wierszy z B5. Wspólne słowniki mają klucz pusty. Wersje historyczne, aliasy i lokalizacje należą do katalogu ścieżki aktywnej przez `product_id` i `obs_id`. `digest` obejmuje `parts` i `history`. `check` obejmuje dowody wraz z polami identyfikacji archiwum, korzenia, reguł i dekodera z nagłówka. Token służy osobno do koordynacji publikacji. Żadne z tych pól nie jest decyzją o dostępie.

Zakresy BINARY od `katalog/` włącznie do `katalog0` wyłącznie korzystają z indeksów ścieżek. W `review_queue` podajemy rodzaje zgłoszeń. `collection`, `replacement_candidates` i `file_digest` wiążą skład, OBJECT i SHA. Wyszukiwania grup kluczy korzystają z `json_each` i kluczy głównych lub unikalnych. Nie dodano indeksu. Pomocniczy `archive.db.verified` opisuje pojedynczy lokalny obraz. Nie należy do schematu ani kopii logicznej.

## B5 · dowody przyrostowe w schemacie v2

[Odświeżanie](b5.md) zachowuje DDL. `generation.validation_json` w formacie 2 zawiera liczniki, mapę `history` oraz `digest`. Dla każdej tabeli sortujemy 32-bajtowe SHA-256 kanonicznych wierszy w kolejności kolumn DDL i haszujemy ich konkatenację. Skrót całej projekcji obejmuje mapę tych wyników i dowody historii. Nie zależy od kolejności INSERT. W mapie historii kluczem jest skrót transakcji, dowodów manifestu, rekordu i odcisku poprzedniego FITS. Wartość logiczna mówi, czy oryginał przeszedł sprawdzenie. Zmiana odcisku w kopii może zmienić ten skrót przy zachowaniu tych samych produktów.

`finding_id` jest pierwszymi 60 bitami SHA-256 pól zgłoszenia i numeru wystąpienia wśród identycznych zgłoszeń. Kolizja uniemożliwi publikację przez konflikt PK. Dowody dopasowań porządkujemy po składowych ścieżki jak w skanie ZIP, członków po MJD UTC i ścieżce. `membership.path` ma UNIQUE i pozwala zmienić zbiór lub epokę tego samego pliku jednym UPDATE. Pozostałe tabele porównujemy po PK. Zmiana generacji nie unieważnia `dataset.summary_digest`. Weryfikacja obejmuje wszystkie kolumny oraz FK. Skróty służą kontroli spójności w prywatnym stanie.

## Decyzje o zapisie

- **Jedna bieżąca generacja.** Wersja 4 dotyczy prototypu fazy A. B2 nadaje tej samej strukturze produkcyjne `application_id=0x52543441` i `user_version=1`. Pusta baza nie ma generacji. Jedyny wiersz `generation` identyfikuje zawartość całej spójnej migawki. Ma niepowtarzalny token, poprzednika, ewentualny tx, namespace, tożsamość root, czas UTC, skrót rejestru, wersje identyfikacji, widma i dekodera oraz wynik walidacji. Zapisać też wersję aplikacji z `importlib.metadata.version("rt4-online")`, przypiętą rewizję SALSY, wersję audytu, liczby i bilans błędów. Zero wierszy oznacza brak gotowego indeksu. Nie kopiujemy członkostwa przy każdym refresh. Poprzedni token nie pozwala odpytać historii. Starszą naukę odtwarzają oryginały, historia i manifest rewizji. Kreskowana relacja z finding jest logiczna, wszystkie tabele bieżące mają ten sam zakres.
- **Dowody.** `physical_file` obejmuje też odrzucenia. Kluczem kopii jest ścieżka w jednym root. Stat to pięć liczb bez utraty ns, SHA dotyczy bajtów. Przy braku odczytu dopuszczamy NULL. Zapisywać wybrane karty obu HDU i uporządkowane wystąpienia kart audytu z komentarzami, duplikatami, typami, ostrzeżeniami i kompresją. Zachować źródłowe wartości, błędy dekodera i wyprowadzoną linię oddzielnie. Pełny nagłówek pozostaje w oryginale. `finding` przyjmuje również brakujące ścieżki, konflikty folderów, wstrzymane klucze i błędy list bez sztucznego FK do opublikowanego zbioru. Bez widm, próbek, RAW, FITS BLOB i pickle.
- **Reguły.** `registry.document_json` przechowuje zwalidowany dokument kanoniczny o wskazanym skrócie. `transition` jest jego bieżącą projekcją do filtrowania. Jeden katalog pasma może obsługiwać kilka linii. `settings_json` zachowuje m.in. podzbiory dyskretne i legacy. Nie powtarzać klasyfikatora w SQL. Całą projekcję i wszystkie zależne decyzje walidować przy zmianie zasad. Zmiana samego dekodera może wymagać ponownego odczytu dowodów. Zachować oddzielne metadane zatwierdzonego strojenia.
- **Tożsamość.** `observation` wiąże pomiar z instrumentem i przestrzenią dostawcy. `product` przechowuje wersję, natywne konwencje i skrót. [Dalszy diagram i uzasadnienie siedmiu relacji](reduction-provenance.md) prowadzą od tego produktu do wykonania, RAW i faktycznych wersji tabel. Złożony FK odrzuca poprzednika z innego pomiaru, drugi chroni parę produkt–skrót w pliku. Unikalność samej sumy nie jest wymagana. Historia transakcji pozostaje na dysku. [Zasady wieloinstrumentalne](multi-observatory.md) obejmują rekonstrukcję kluczy i braki.
- **Katalog.** Dla dotychczasowej przestrzeni RT4 zachować `archive_pilot.dataset_id`. Unikalność obejmuje namespace, dokładny OBJECT i linię. Filtr zbiorczy działa na katalogu, paśmie i linii, potem dokładnych ID. Dodatkowe namespace dopiero po uzgodnieniu importu. Dzisiejsze grupowanie po katalogu nie wymaga wiedzy o fizycznym źródle. `alias` wiąże etykietę z produktem, a przez obserwację z potwierdzonym źródłem. Dopuszcza tę samą nazwę dla różnych źródeł. Prywatna etykieta nie staje się publiczna po udostępnieniu innej wersji. Szukanie w UI pozostaje początkowo w JS na dozwolonych podsumowaniach. Indeks dokładnych kluczy nie przyspieszy arbitralnego fragmentu nazwy. Nie zakładać zgodności SQLite NOCASE z regułami JS ani dodawać FTS bez pomiarów.
- **Skład i flagi.** Jedna ścieżka należy do najwyżej jednego podstawowego datasetu live. Sumę aliasów tworzy zapytanie. `dataset_flag` wyraża również listę bez trafień. `flag_record` zachowuje porządek, powtórzenia i nazwy bez dopasowania. `member.excluded` liczy istnienie rekordu w przypisanej liście. Powtórne wystąpienie nazwy w liście nie powiela epoki. Przy zapisie zawsze zachować surowe bajty sidecar i użyć istniejącego parsera. Nie utrwalać w indeksie wykluczeń sesyjnych.
- **Celowe powtórzenia.** MJD w `physical_file` służy analizie także odrzuconych kandydatów, w `observation` wspólnej osi, w `membership` porządkowi inwentarza. Planista może nadal sortować wybór po uwzględnieniu polityki. Podobnie powtarzamy SHA, pasmo i dokładny OBJECT dla kontroli oraz doboru celu. Rezygnujemy na razie z liczników materializowanych na stałe, bo zależą od polityki i filtrów. Rzadko czytane dowody są w JSON. Rozbijanie wszystkich kart na wiersze pomnożyłoby liczbę zapisów bez zysku dla Open.
- **Walidacja przed COMMIT.** Same FK nie dowodzą poprawności naukowej. Wymagać jednego head, zgodności projekcji z rejestrem, braku cykli wersji, poprawnych ścieżek, JSON i hashy, kompletnej sumy przyjętych i wstrzymanych rekordów. Członek musi mieć zgodne niepuste klucze produktu i MJD, właściwe OBJECT, linię, katalog, pasmo, namespace, zgodny czas i flagi. Walidować złączenia względem dowodów, granice i porządek porównywać z ZIP. Wycofać transakcję przy pierwszej niespójności. Unikalność kluczy pozostaje ochroną także przy wyścigu.

## Dlaczego na obserwację przypada najwyżej jeden punkt

W pierwszym prototypie `member` miał po jednym wierszu na ścieżkę. Dołączenie produktu i praw odczytu pozostawiało wszystkie jego kopie i wszystkie dostępne redukcje. Dwie różne decyzje rozwiązują ten problem.

1. `approved_product` ma PK `(obs_id, catalogue)`. `CHECK` dopuszcza `public` i `internal`, a złożony FK wymaga produktu tego samego pomiaru. `decision_ref` wskazuje zatwierdzenie w trwałym manifeście. Oba wpisy mogą wskazać jedną wersję bez powielania plików lub redukcji. W jednym katalogu nie wolno rozstrzygać konfliktu czasem, tekstem, kolejnością, `rowid`, `MAX` ani `supersedes`. Wycofać sprzeczną operację i przekazać ją do oceny.
2. `product_location` ma PK `product_id` i dokładnie jeden rodzaj wskazania. Para aktywna ścieżka–produkt musi istnieć w `physical_file`, a para zbiór–ścieżka w `membership`. Inne kopie pozostają w inwentarzu. Dla historii `history_ref` wskazuje pozycję zweryfikowanego manifestu. `CHECK` wymaga wtedy zachowanego klucza porządku, MJD UTC i pierwotnej nazwy pliku. Stan początkowy lokalizacji to `unverified`.
3. [Polityka](access-policy.md) wyznacza `selection`. Warunki dla obu katalogów są rozłączne. Ścieżka publiczna wymaga prawa publicznego. W trybie wewnętrznym pomija ona pomiar, gdy istnieje uprawnione wskazanie wewnętrzne. `visible` dopuszcza tylko włączone zbiory i zweryfikowane członkostwo. `scientific_point` pomija wykluczone, dołącza najwyżej jedną redukcję i osobno zbiera cytowania. `historical` sprawdza dokładną wersję bez wyboru katalogowego.

## Kopia historyczna w zwykłym katalogu

`catalogue_member` odczytuje przypisanie do zbioru z `product_location`. Dla pliku aktywnego korzysta z `membership` oraz nazwy z `physical_file`. Przy podmianie zachowujemy w potwierdzeniu oryginalny zbiór, MJD, wewnętrzny klucz sortowania przy równym czasie i nazwę pliku docelowego przed podmianą. Po przeniesieniu jej do historii odczyt nie wymaga żadnego aktywnego pliku tej wersji. Nie zaglądamy do pliku, który obecnie nosi tę samą nazwę.

Zachować w indeksie także zbiory obsługiwane wyłącznie z historii. ID, namespace, OBJECT, linia, pasmo i przypisanie katalogowe wynikają z potwierdzonego składu. Zachować te dowody w manifeście. Zmiana ich znaczenia wymaga osobnego uzgodnienia, bez nadpisywania metadanych publicznych danymi nowej redukcji. Czas pierwotny i instrument pochodzą z obserwacji, jednostka, oś, aliasy, warunki użycia i redukcja z wybranej wersji. Aplikacja weryfikuje tożsamość, stan polityki z drugiej bazy, manifest, zgodność kopii z SHA produktu, zakres flag i klasyfikację również przy odbudowie. Niepewna lokalizacja nie bierze udziału w odczycie.

## Flagi plików zgodne z Desktop i Online

**Decyzja PI.** Kluczem dopasowania jest tożsamość właściwej listy `flagged_obs.dat` i dokładna nazwa pliku z rozróżnieniem wielkości liter. [Parser](../../src/rt4_online/flags.py) czyta UTF-8 do 1 MiB, uwzględnia CRLF, pomija puste wiersze i bierze część po ostatnim `/`. Zachować powtórzenia i niedopasowane wpisy. `EXISTS` daje jeden wynik niezależnie od liczby trafień. Obserwacja, redukcja i katalog nie mają własnych flag.

- [live_flags](../../src/rt4_online/archive_live.py) i [associate_flags](../../src/rt4_online/archive_pilot.py) ustalają zakres pasma albo folderu. `dataset_flag` wskazuje bieżącą listę przez ścieżkę względną w przestrzeni archiwum, także przy zerze trafień. Wspólna lista dotyczy wszystkich przypisanych zbiorów. Ta sama nazwa w innym zakresie nie dziedziczy wpisu. Potwierdzony brak listy oznacza brak wykluczeń. Niebezpieczny, niejednoznaczny lub niezweryfikowany zakres wstrzymuje udostępnienie grupy. Składnik przypięty bez listy nie pożycza jej od sąsiada.
- [Podmiana](../../src/rt4_online/archive_replacement.py) zachowuje nazwę docelową i bajty listy. Zastąpienie `R1.fits` pod tą nazwą zachowuje dopasowanie. Osobny `private.fits` tej samej obserwacji wymaga własnego trafienia. [Zapis](../../src/rt4_online/archive_write.py) weryfikuje pełny zakres i wystąpienia przed Apply, odrzuca niejednoznaczną zmianę części wystąpień i zachowuje pozostałe bajty. Nie rozszerzać uprawnień do zapisu przez odczyt historyczny.
- **Minimalne rozszerzenie dla historii.** Produkcja nie obsługuje zwykłego katalogu zasilanego z historii. W potwierdzeniu zachować pierwotną ścieżkę i nazwę, ID zbioru, zakres oraz tożsamość listy. Przy odbudowie zweryfikować aktualne przypisanie dla oryginalnego położenia. Nierozstrzygnięte mapowanie zatrzymać do oceny. `catalogue_member` dopasowuje `history_basename` do aktualnych rekordów tej listy przez `dataset_id`. Nazwa kopii technicznej nie ma znaczenia. Historyczny skrót i dawne trafienie są dowodem przebiegu operacji. Po dopisaniu lub usunięciu `R1.fits` oba odczyty tej nazwy w tym samym zakresie odzwierciedlają bieżącą listę.
- `ArchiveFlags` zachowuje pełny skład, archiwalną maskę startową i osobno edytowaną maskę rewizji sesji. Zmiana lokalna nie zmienia listy ani innej sesji. Ponowne otwarcie czyta stan archiwalny. Open i nauka pomijają wykluczone pliki, przy braku aktywnych pomiarów Open zgłasza `all_excluded`. Uprawniony użytkownik może pobrać oryginały. Odtworzenie przypiętej analizy korzysta z jej zapisanej maski i dokładnych produktów po sprawdzeniu dzisiejszych praw.

Punkty odniesienia obejmują [podmianę](../../tests/test_archive_replacement.py), [sesje](../../tests/test_archive_flags.py), [zapis](../../tests/test_archive_write.py), [wspólne listy](../../tests/test_archive_frequency.py) i [pobieranie](../../tests/test_archive_download.py).

## Co robi planista

[Wyniki](results/queries.json) obejmują 29 poleceń `EXPLAIN QUERY PLAN` i wiersze z ośmiu sztucznych obserwacji. Kontekst planów to członek M2O w trybie wewnętrznym w etapie B. W etapie C dodatkowo zapisano wyniki publiczne i porównano je z etapem A. Sekcja `INTERNAL ONLY` obejmuje pełny inwentarz i zależności, bez ograniczeń odbiorcy. Plany nie mierzą kosztu działającego backendu.

| Nazwa w queries.sql | Istotny krok | Wniosek |
|---|---|---|
| discovery, groups | `SCAN l USING INDEX locations_by_dataset` przy pełnym przeglądzie, `collection` i `locations_by_dataset` dla grup | Ograniczony katalog wymaga sprawdzenia praw. DISTINCT i kolejność zużywają pamięć tymczasową |
| alias, by_source | `alias_search` i `source_time` | Dostępność każdej nazwy i obserwacji zależy od wybranej wersji |
| open, downloads | `locations_by_dataset`, `flag_match` i `USE TEMP B-TREE FOR ORDER BY` | Dostęp po ID zbioru, porządek według MJD, pierwotnej ścieżki i ID obserwacji. Przywracanie flag w sesji wymaga także wierszy wykluczonych |
| series, export | `source_time`, PK wyboru, indeks `products_in_papers` | Publikacje i zgody nie mnożą wierszy. Cykl odczytu sprawdza prawo przed wydaniem |
| generation, duplicate, replacement, review | `INTEGER PRIMARY KEY`, `file_digest`, `replacement_candidates` i `review_queue` | Wewnętrzny filtr celu zwraca trzy równoczesne ścieżki, po dodaniu kopii i korekty pięć. Do wyboru potrzeba instrumentu i wersji |
| raw_inputs, calibration_inputs, reproducibility | Unikalny indeks produktu w `reduction`, PK list po ID wykonania i pozycji | Osobne odczyty wejść. Porównać koszt powtórzonych podzapytań z walidacją całych manifestów |
| artifact_products, published_dependencies | `artifact_versions`, `calibration_usage` i `products_in_papers` | Przejście od skrótu lub wydania do wyników i prac niezależnie od bieżącego wyboru |

Do pomiaru B pozostają plany po ANALYZE na skali pilota, pamięć tymczasowych sortowań, koszt `file_spectrum`, `shared_list`, zapytań katalogowych i zapisów indeksów wtórnych. Wykonać te same zapytania bez zbędnych indeksów i porównać strony WAL. DDL v1 jest instalowany przez B2. Weryfikacja zapytań na indeksie z FITS pozostaje w planie.
