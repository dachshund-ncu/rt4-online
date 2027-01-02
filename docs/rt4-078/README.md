# RT4-078 · Indeks archiwum

PI zaakceptował [fazę A](https://github.com/dachshund-ncu/rt4-online/pull/30), [B1](https://github.com/dachshund-ncu/rt4-online/pull/31), [B2](https://github.com/dachshund-ncu/rt4-online/pull/32) i [B3](https://github.com/dachshund-ncu/rt4-online/pull/33) (`6bd2eb2`). PI przyjął również [B4](https://github.com/dachshund-ncu/rt4-online/pull/34) w `4e53de3`. [B1](b1.md) wydziela interfejs odczytu i dowody dla zapisu. [B2](b2.md) dodaje jawną inicjalizację SQLite, weryfikację, kopię i próbę odtworzenia. Jedynym aktywnym indeksem live pozostaje `rt4-live-index-v2`. [B3](b3.md) dodaje pełną budowę równoległego indeksu SQLite z FITS i porównanie z ZIP. [B4](b4.md) udostępnia operatorowi jednorazowe porównanie selektywnych odczytów i zachowania aplikacji. Konta, import partnerów i aktywacja SQL pozostają w planie.

Zakres uzgodnień obejmuje [#79](https://github.com/dachshund-ncu/rt4-docs/issues/79), [#146](https://github.com/dachshund-ncu/rt4-docs/issues/146) i [#150](https://github.com/dachshund-ncu/rt4-docs/issues/150).

## Najważniejsze wyniki

Na drugiej kopii 74 255 FITS i 426 zbiorów budowa zajęła 211,41 s. Dodanie jednego FITS przez skan kosztowało 15,12 s, w tym 7,42 s audytu MOLECULE i 2,35 s przygotowania ZIP. Niezmieniony refresh trwał 5,45 s bez publikacji. Pierwszy odczyt nowej generacji zatrzymał czytelnika na 1,36 s. Wybór G107 zajmował ok. 8 ms z 5,83 s otwierania. Szczegóły obu przebiegów, pamięć i zapisane bajty są w [raporcie](baseline-performance.md).

Warto sprawdzić, ile zyskamy na odczycie samych potrzebnych wierszy i przyrostowym zapisie. Utrzymać dotychczasową walidację, oryginały, historię oraz rozdział odczytu, zapisu i warunków naukowego użycia. [Pomiary B4](results/b4.json) porównują odczyty obu indeksów w oddzielnych procesach na tych samych próbkach syntetycznych.

### Przyjęte zasady PI

[Dwa kręgi dostępu](access-policy.md) obejmują publiczny odczyt bez konta oraz dostęp członków M2O na podstawie umowy. Zgody indywidualne są opcjonalne. Role administracyjne pozostają niezależne. W serii mieszanej preferujemy uprawniony wybór wewnętrzny, następnie niezależny publiczny.

[Flagi plików](schema.md) zachowują reguły Desktop i Online. W historii sprawdzamy oryginalną nazwę w aktualnej właściwej liście `flagged_obs.dat`. Dawny stan jest dowodem, a maska przypiętej analizy pozostaje częścią jej zapisu.

Dla każdej obserwacji zatwierdzamy niezależnie wersję publiczną i wewnętrzną. Po prywatnej podmianie gość nadal znajduje R1-v1, otwiera ją i eksportuje z historii. Właściciel może wybrać wewnętrzną R1-v2 albo jawnie odtworzyć wybór publiczny. Upływ embarga na v2 sam nie zmienia katalogu. Po promocji v2 praca Paper nadal wskazuje oryginał v1. [Macierz wyboru i etapy A–E](access-policy.md).

Każdy wynik zawiera najwyżej jeden punkt na pomiar. Uprawnienia ograniczają wynik przed liczeniem i analizą. W próbie z dwiema redukcjami liczba punktów spadła z 2 do 1, przy dwóch kopiach z 2 do 1, łącznie z 3 do 1. Równoczesne pomiary RT4, iMet i HartRAO pozostały trzema punktami.

Po prywatnej korekcie opublikowany oryginał zachowuje własne powiązanie z pracą i tabelą A. Jego dokładny odczyt wymaga aktualnego prawa i dostępności. Brak wejść redukcji wyklucza potwierdzenie odtwarzalności. Prototyp rozróżnia wersje tabel pod tą samą nazwą, współdzielone bajty oraz zmiany SALSY i parametrów. Pełne wersjonowanie i powtórzenie redukcji należą do RT4-131.

| Pytanie do przeglądu | Materiał |
|---|---|
| Co zatwierdza PI i w jakiej kolejności? | [Decyzje](decisions-for-pi.md) · [Kroki B1–B8](implementation-plan.md) |
| Które ścieżki zależą od ZIP? | [Audyt kodu](current-architecture.md) · [Dwa diagramy przepływu](data-flow.md) |
| Co mierzymy na kopii? | [Metoda i wyniki](baseline-performance.md) · [Skrypt pomiarowy](benchmarks/zip_baseline.py) · [Wyniki ZIP](results/zip.jsonl) |
| Jak odpytać indeks? | [ERD i uzasadnienie](schema.md) · [DDL](schema.sql) · [SQL](queries.sql) · [Wiersze i EXPLAIN](results/queries.json) |
| Jak rozróżnić równoczesne obserwacje i wersje? | [RT4, iMet i HartRAO](multi-observatory.md) · [Polityka, publikacje i macierz](access-policy.md) |
| Jak odtworzyć drogę od FITS do RAW i tabel? | [Proweniencja, drugi ERD i granice RT4-131](reduction-provenance.md) · [Dane syntetyczne](benchmarks/synthetic.py) |
| Co przy przerwaniu operacji? | [Blokady, commit, macierz awarii i kopie](transactions-and-recovery.md) · [Aktywacja i powrót](migration-and-rollback.md) |

## B4.5 · [przyjęte przez PI](https://github.com/dachshund-ncu/rt4-online/pull/35) w `9f076ef`

[Materializowane podsumowania](b4.5.md) przenoszą agregację z pierwszego odczytu do pełnej budowy. [Schemat v2](schema.md) wymaga [odbudowy na osobnej kopii](migration-and-rollback.md). [Pomiary B4 i B4.5](results/b4.5.json) wykonano na tych samych drzewach testowych. Zmiana dotyczy tylko jawnie uruchamianego indeksu porównawczego. Przebiegi B4.5 są punktem odniesienia dla [B5](b5.md).

## B5 · [przyjęte przez PI](https://github.com/dachshund-ncu/rt4-online/pull/36) w `68ed4dd`

Na izolowanej kopii operator wykonuje `index build`, potem `index refresh` po zmianach w systemie plików. [Instrukcja, zależności i wyniki](b5.md) · [Dane pomiarowe](results/b5.json). Skan obejmuje całe drzewo, dekodowanie i zapis są przyrostowe. Start, timer, zwykłe `refresh` i WWW korzystają nadal z ZIP v2. Koordynacja zmian plików i bazy w B6 wymaga odrębnej decyzji.

## B5.5 · do przeglądu PI

[Selektywne odświeżanie](b5.5.md) zachowuje pełny wykaz metadanych na dysku. Sprawdzony obraz bazy pozwala pominąć odczyt niezmienionych obserwacji. Przed pierwszą próbą wykonać [jednorazową budowę](migration-and-rollback.md) na osobnej kopii. [Wyniki pomiarów i profilu B5](results/b5.5.json).

## Granice weryfikacji

[Walidator](benchmarks/validate.py) wykonuje całą próbę w pamięci i w pustym pliku tymczasowym, porównuje wiersze i plany, a następnie ponownie otwiera plik tylko do odczytu. Wystarczy Python z `sqlite3` obsługującym `STRICT` i JSON. Przykład z katalogu repozytorium dla tej samej wersji SQLite co zapisany raport (3.51.2) pozwala również porównać wynik bajt po bajcie.

```bash
python -B docs/rt4-078/benchmarks/validate.py | cmp - docs/rt4-078/results/queries.json
```

| Próby syntetyczne | Sprawdzony wynik w obu trybach |
|---|---|
| A–F, flagi | Dopasowanie nazwy, podmiana, osobne pliki, współdzielona lista, powtórzenia, historia i przypięta maska |
| G–M, dostęp | Dwa kręgi, nowa epoka M2O, wyjątek, wygaśnięcie i cofnięcie, ukryty import oraz trzy role operacyjne |
| A–F, dwa katalogi | Oba wskazania na v1, potem prywatna v2, v1 w historii. Ten sam publiczny wynik przed i po podmianie, jawny wybór publiczny właściciela |
| G–M, dwa katalogi | Osiem profili odczytu, skład mieszany, promocja, publikacja, cofnięcia i brak lub uszkodzenie kopii |
| N–Q, dwa katalogi | Kopie i wspólne zatwierdzenia bez duplikatów, cytowania i warunki użycia na wersję, odbudowa, rollback i ograniczenia kluczy |
| K–N, redukcje | Dwa RAW i dwie tabele na wykonanie, zmiana A na B oraz osobno zmiana SALSY albo parametru. Praca zachowuje A |
| O–S, redukcje | Historia nieznana, X w K, brak lub zły skrót, cztery wydania z trzema zestawami bajtów, osobne zgody na wejścia |
| SQL | 29 zapytań z planami, 29 odrzuconych operacji. `integrity_check` zwraca `ok`, `foreign_key_check` zero naruszeń |

Wszystkie stany weryfikacji są symulowane. Próba nie zapisuje prawdziwych artefaktów ani nie wykonuje redukcji. Plany mogą się zmienić wraz z biblioteką. Wcześniejsze dwa przebiegi ZIP na niezależnych kopiach i próby z publicznymi plikami `sample_data/` pozostają bez zmian. [Metoda odtworzenia pomiarów ZIP](baseline-performance.md#odtworzenie).

W pierwotnej fazie A zestaw poniżej przeszedł na Pythonie 3.13 w środowisku uv.lock. **612 testów** obejmuje dotychczasowy kod. `pip check` nie wykazał niespełnionych zależności. Nie jest to pełny odbiór aplikacji. Nie przeprowadzano migracji, prób awarii przyszłego backendu, rzeczywistego restore Restic, uruchomienia partnerów ani wdrożenia na Dachstudzie.

```bash
uv run --offline --locked python -m pytest -q tests/test_archive*.py \
  tests/test_molecule.py tests/test_transitions.py tests/test_mixed_rest.py tests/test_pilot.py
pip --no-cache-dir --python .venv check
```

## Materiały źródłowe

- [Odbiór RT4-110](https://github.com/dachshund-ncu/rt4-docs/tree/b0f426a06fb6e37d5b2b05642b3d7353b3f5496e/docs/rt4-110) wyznacza próby porównawcze dotyczące selekcji, pobierania, SSDDR, pochodzenia produktów i nauki. [#1](https://github.com/dachshund-ncu/rt4-docs/issues/1) dotyczy zgodności inwentarzy, [#44](https://github.com/dachshund-ncu/rt4-docs/issues/44) etykiet i strojenia.
- [#25](https://github.com/dachshund-ncu/rt4-docs/issues/25) określa zakres wymiany, [#65](https://github.com/dachshund-ncu/rt4-docs/issues/65) role, [#147](https://github.com/dachshund-ncu/rt4-docs/issues/147) wymagania odtwarzalnych analiz.
- [#41](https://github.com/dachshund-ncu/rt4-docs/issues/41), [#98](https://github.com/dachshund-ncu/rt4-docs/issues/98), [#120](https://github.com/dachshund-ncu/rt4-docs/issues/120) i [#121](https://github.com/dachshund-ncu/rt4-docs/issues/121) określają granice utrzymania, kopii, audytu i rollbacku.
