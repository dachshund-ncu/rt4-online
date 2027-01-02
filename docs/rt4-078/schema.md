# Model relacyjny indeksu

[DDL v1](schema.sql) · [Zapytania z parametrami](queries.sql) · [Wyniki i pełne plany](results/queries.json) · [Uruchomienie](baseline-performance.md)

Prototyp działa w pustej bazie przez standardowy `sqlite3`. Nie czyta pilota ani FITS. Wybieramy SQL z parametrami, bez ORM, serwera i rozszerzeń. Kontrola transakcji, `Connection.backup` i plany są dostępne w bibliotece standardowej. Koszt to ręczne odwzorowanie wyników i jawna obsługa wersji bibliotek systemowych.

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
    SOURCE ||--o{ ALIAS : "nazwy"
    SOURCE o|--o{ OBSERVATION : "potwierdzenie"
    OBSERVATION ||--o{ PRODUCT : "wersje redukcji"
    PRODUCT o|--o{ PRODUCT : "supersedes"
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

## Decyzje o zapisie

- **Jedna bieżąca generacja.** `PRAGMA user_version=1` opisuje DDL. Jedyny wiersz `generation` identyfikuje zawartość całej spójnej migawki. Ma niepowtarzalny token, poprzednika, ewentualny tx, namespace, tożsamość root, czas UTC, skrót rejestru, wersje identyfikacji, widma i dekodera oraz wynik walidacji. Zapisać też wersję aplikacji z `importlib.metadata.version("rt4-online")`, przypiętą rewizję SALSY, wersję audytu, liczby i bilans błędów. Zero wierszy oznacza brak gotowego indeksu. Nie kopiujemy członkostwa przy każdym refresh. Poprzedni token nie pozwala odpytać historii. Starszą naukę odtwarzają oryginały, historia i manifest rewizji. Kreskowana relacja z finding jest logiczna, wszystkie tabele bieżące mają ten sam zakres.
- **Dowody.** `physical_file` obejmuje też odrzucenia. Kluczem kopii jest ścieżka w jednym root. Stat to pięć liczb bez utraty ns, SHA dotyczy bajtów. Przy braku odczytu dopuszczamy NULL. Zapisywać wybrane karty obu HDU i uporządkowane wystąpienia kart audytu z komentarzami, duplikatami, typami, ostrzeżeniami i kompresją. Zachować źródłowe wartości, błędy dekodera i wyprowadzoną linię oddzielnie. Pełny nagłówek pozostaje w oryginale. `finding` przyjmuje również brakujące ścieżki, konflikty folderów, wstrzymane klucze i błędy list bez sztucznego FK do opublikowanego zbioru. Bez widm, próbek, RAW, FITS BLOB i pickle.
- **Reguły.** `registry.document_json` przechowuje zwalidowany dokument kanoniczny o wskazanym skrócie. `transition` jest jego bieżącą projekcją do filtrowania. Jeden katalog pasma może obsługiwać kilka linii. `settings_json` zachowuje m.in. podzbiory dyskretne i legacy. Nie powtarzać klasyfikatora w SQL. Całą projekcję i wszystkie zależne decyzje walidować przy zmianie zasad. Zmiana samego dekodera może wymagać ponownego odczytu dowodów. Zachować oddzielne metadane zatwierdzonego strojenia.
- **Tożsamość.** `observation` wiąże pomiar z instrumentem i przestrzenią dostawcy. `product` przechowuje wersję, warunki redukcji i kalibracji oraz skrót. Złożony FK odrzuca poprzednika z innego pomiaru, drugi chroni parę produkt–skrót w pliku. Unikalność samej sumy nie jest wymagana. Historia transakcji pozostaje na dysku. [Zasady wieloinstrumentalne](multi-observatory.md) obejmują rekonstrukcję kluczy i braki.
- **Katalog.** Dla dotychczasowej przestrzeni RT4 zachować `archive_pilot.dataset_id`. Unikalność obejmuje namespace, dokładny OBJECT i linię. Filtr zbiorczy działa na katalogu, paśmie i linii, potem dokładnych ID. Dodatkowe namespace dopiero po uzgodnieniu importu. Dzisiejsze grupowanie po katalogu nie wymaga wiedzy o fizycznym źródle. `alias` dopuszcza tę samą nazwę dla różnych źródeł. Szukanie w UI pozostaje początkowo w JS na dozwolonych podsumowaniach. Indeks dokładnych kluczy nie przyspieszy arbitralnego fragmentu nazwy. Nie zakładać zgodności SQLite NOCASE z regułami JS ani dodawać FTS bez pomiarów.
- **Skład i flagi.** Jedna ścieżka należy do najwyżej jednego podstawowego datasetu live. Sumę aliasów tworzy zapytanie. `dataset_flag` wyraża również listę bez trafień. `flag_record` zachowuje porządek, powtórzenia i nazwy bez dopasowania. `member.excluded` liczy istnienie rekordu w przypisanej liście. W przeciwieństwie do zwykłego JOIN duplikat nie powiela epoki. Przy zapisie zawsze zachować surowe bajty sidecar i użyć istniejącego parsera. Nie utrwalać w indeksie wykluczeń sesyjnych.
- **Celowe powtórzenia.** MJD w `physical_file` służy analizie także odrzuconych kandydatów, w `observation` wspólnej osi, w `membership` kolejności bez sortowania pojedynczego datasetu. Podobnie powtarzamy SHA, pasmo i dokładny OBJECT dla kontroli oraz doboru celu. Rezygnujemy na razie z liczników materializowanych na stałe, bo zależą od polityki i filtrów. Rzadko czytane dowody są w JSON. Rozbijanie wszystkich kart na wiersze pomnożyłoby liczbę zapisów bez zysku dla Open.
- **Walidacja przed COMMIT.** Same FK nie dowodzą poprawności naukowej. Wymagać jednego head, zgodności projekcji z rejestrem, braku cykli wersji, poprawnych ścieżek, JSON i hashy, kompletnej sumy przyjętych i wstrzymanych rekordów. Członek musi mieć zgodne niepuste klucze produktu i MJD, właściwe OBJECT, linię, katalog, pasmo, namespace, zgodny czas i flagi. Walidować złączenia względem dowodów, granice i porządek porównywać z ZIP. Wycofać transakcję przy pierwszej niespójności. Unikalność kluczy pozostaje ochroną także przy wyścigu.

## Co robi planista

Poniższe plany pochodzą z `EXPLAIN QUERY PLAN` na siedmiu syntetycznych epokach. Model planów nie jest benchmarkiem SQLite. Plik wynikowy zawiera kroki dla wszystkich zapytań i zwrócone wiersze. Pierwsze osiem zapytań to operacje wewnętrzne na pełnym indeksie, w przykładzie wszystko jest włączone. Interfejs po wdrożeniu polityk musi zaczynać od ograniczonej relacji [visible](access-policy.md).

| Nazwa w queries.sql | Istotny krok | Wniosek |
|---|---|---|
| generation, alias, groups | `INTEGER PRIMARY KEY`, `COVERING INDEX alias_search`, `INDEX collection` | Wersja, dokładna nazwa i grupa bez dekodowania kart |
| open | `COVERING INDEX sqlite_autoindex_membership_2 (dataset_id=?)`, wyszukanie ścieżki i `flag_match` | Kolejność po PK, sprawdzenie flagi na członka. Wynik odpowiada aktywnemu podzbiorowi. Do odtwarzalnych flag sesji pobrać też wiersze wykluczone |
| downloads | te same wyszukania i `USE TEMP B-TREE FOR ORDER BY` | Scalenie wielu aliasów wymaga posortowania wyboru. Nie materializuje całego archiwum w Pythonie |
| duplicate, replacement | `file_digest` i `replacement_candidates` | Wszystkie wpisy, także review. Drugi filtr daje trzy równoczesne wyniki w próbie. Konieczna dalsza kontrola instrumentu i wersji |
| review | `review_queue` | Strona jednego typu w kolejności ścieżek |
| by_source | `source_time`, `file_product`, indeksy powiązań oraz `MATERIALIZE papers` | Wersja demonstracyjna agreguje publikacje. Przed #146 sprawdzić koszt, ograniczyć do kandydujących produktów przy dużej bibliografii |

Do pomiaru B pozostają plany po ANALYZE na skali pilota, pamięć tymczasowych sortowań, koszt `file_spectrum`, `shared_list`, zapytań katalogowych i zapisów indeksów wtórnych. Wykonać te same zapytania bez zbędnych indeksów i porównać strony WAL. DDL jest propozycją do weryfikacji.
