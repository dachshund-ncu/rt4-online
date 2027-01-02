# Od wersji FITS do użytych RAW i tabel kalibracyjnych

W [#79](https://github.com/dachshund-ncu/rt4-docs/issues/79) sprawdzamy, czy po zmianie kalibracji nadal można ustalić pochodzenie konkretnego wyniku. [RT4-131](https://github.com/dachshund-ncu/rt4-docs/issues/150) obejmie utrwalenie artefaktów, wspólny format manifestu i rzeczywiste powtórzenie redukcji. W fazie A wszystkie identyfikatory, skróty i stany weryfikacji są syntetyczne. Prototyp nie otwiera plików naukowych.

## Dwa niezależne pytania

1. **Czy można pobrać wynik?** Dla konkretnego produktu sprawdzamy identyfikatory, SHA-256 oryginału, dostępność wskazanej kopii i bieżące prawo odczytu. Brak dawnych RAW, tabel lub oprogramowania nie unieważnia zweryfikowanego FITS.
2. **Czy mamy dowody i wejścia potrzebne do ponownego wykonania?** Potrzebny jest zweryfikowany manifest we wspieranej wersji, komplet zgodnych wejść, znany stan kalibracji oraz sprawdzone środowisko. Można je mieć nawet po utracie wyjściowego FITS. Prawo użycia wejść sprawdzamy osobno. Gotowość do próby nie dowodzi zgodności wyniku.

## Relacje w [DDL](schema.sql)

```mermaid
erDiagram
    PRODUCT ||--o| REDUCTION : "dokładny FITS i SHA"
    REDUCTION ||--|{ REDUCTION_RAW : "kolejność, role i skany"
    RAW_INPUT ||--o{ REDUCTION_RAW : "identyfikator i SHA"
    REDUCTION ||--o{ REDUCTION_CALIBRATION : "kolejność i role"
    CALIBRATION_VERSION ||--o{ REDUCTION_CALIBRATION : "faktyczne użycie"
    CALIBRATION_TABLE ||--o{ CALIBRATION_VERSION : "wydania"
    CALIBRATION_ARTIFACT ||--o{ CALIBRATION_VERSION : "wspólne bajty"
    TELESCOPE o|--o{ CALIBRATION_TABLE : "instrument"
    RECEIVER o|--o{ CALIBRATION_TABLE : "konfiguracja"
    BAND o|--o{ CALIBRATION_TABLE : "pasmo"
```

| Relacja | Dlaczego ma własną tożsamość |
|---|---|
| `raw_input` | Stabilne ID dostawcy z przestrzenią nazw i SHA-256 oryginalnego wejścia. Ten sam RAW może służyć wielu redukcjom. Stan lokalnej weryfikacji zmienia się niezależnie od tożsamości. |
| `calibration_table` | Seria tabel o określonym przeznaczeniu. Instrument, konfiguracja i pasmo mogą być nieznane. Dla znanych kluczy obcych wymagana jest zgodność konfiguracji. |
| `calibration_artifact` | Jeden rekord dostępności na SHA-256 dokładnych bajtów. Współdzielenie bajtów nie przenosi praw do innych wydań. |
| `calibration_version` | Trwałe ID wydania i unikalny klucz wersji w serii. Nazwa pliku, źródło, data utworzenia i zakres obowiązywania mogą być nieznane. Dwa wydania mogą wskazać te same bajty. Ta sama nazwa może dotyczyć zupełnie innych bajtów. |
| `reduction` | Identyfikator wykonania dla jednego wyniku, wersja formatu i SHA manifestu, wersje SALSY i aplikacji, tryb, efektywne parametry z wartościami domyślnymi, stan użycia tabel i oczekiwane liczby wejść. Złożony FK wymaga zgodności ID oraz SHA wyniku. Dla partii zapisać osobne wpisy wynikowe ze wspólnym ID zadania w manifeście. |
| `reduction_raw` i `reduction_calibration` | Dwie uporządkowane listy o niezależnych długościach. Każda pozycja podaje rolę i ID, dla RAW także faktycznie użyte skany. To samo wejście może wystąpić w różnych rolach. Osobne zapytania zachowują kolejność bez iloczynu RAW × tabele × punkty. |

Przedział ważności `[valid_from_utc, valid_until_utc)` w UTC pomaga sprawdzić decyzję reduktora. Dopuszczamy nakładanie się wydań i nieznane granice. O użyciu świadczy wyłącznie powiązanie w zatwierdzonym manifeście. Data obserwacji, dzisiejsza konfiguracja, ścieżka, nazwa tabeli i domyślna wersja z cache nie odtwarzają tego powiązania. Rozbieżność z okresem ważności zgłosić wraz z uzasadnieniem operatora. Zachować rzeczywiste wejście.

| `calibration_state` | Znaczenie w odniesieniu do tabel |
|---|---|
| `applied` | Zastosowano co najmniej jedną wersję. Wymagane wszystkie wskazane role i skróty. |
| `skipped` | Wyraźna decyzja o pominięciu dostępnej metody. Zachować powód i jednostkę. |
| `not_applicable` | Dla tego trybu lub pasma brak właściwej tabeli. |
| `unknown` | Nie ma wiarygodnego rozstrzygnięcia. Także produkt bez wiersza redukcji lub ze źle zweryfikowanym manifestem ma w eksporcie ten stan. |

Dla nowych redukcji X obowiązuje [#114](https://github.com/dachshund-ncu/rt4-docs/issues/114). Domyślnie `not_applicable` i K. Jawny własny współczynnik wymaga zapisania wartości Jy/K, źródła, informacji o jednokrotnym zastosowaniu i jednostki wyjścia Jy w parametrach oraz FITS. Stan tabel pozostaje `not_applicable`. Nie wznawiać starego wyboru CALTAB_X ani nie podstawiać innego pasma. Udokumentowane historyczne użycie zachować w historii. Nie zakazywać go globalnym ograniczeniem SQL.

## Granice weryfikacji

- DDL chroni tożsamości przed zmianą przez `UPDATE`. FK i unikalność pozycji od 1, ograniczenia liczby pozycji i powiązanie wyłącznie ze stanem `applied` chronią kształt list. Aplikacja musi jeszcze przed publikacją porównać całe listy z manifestem, role, skany, jednostki, zgodność sprzętu, daty, poprawność parametrów i wyniku. Identyczne ponowienie wymaga zgodności treści. Konflikt pod tym samym ID kierujemy do oceny. Nie zastępować istniejących danych przez `REPLACE`. Możliwość przebudowy indeksu oznacza, że same wyzwalacze SQL nie chronią trwałych oryginałów.
- `verified` oznacza sprawdzone właściwe bajty, `missing` brak lokalnego egzemplarza, `mismatch` inny skrót, `unverified` brak potwierdzenia. Stan odświeża zaufany weryfikator. Przy braku dowodów nie ustawiać `verified`. Dla RAW zdalnego zachować identyfikator i kontakt dostawcy w prywatnym manifeście, algorytm i oczekiwany skrót. Po uzyskaniu zgody pozyskać kopię, sprawdzić ją od nowa i dopiero wtedy zmienić status. Bez wiarygodnego skrótu zachować niepełny opis w materiale źródłowym i zgłoszenie do oceny.
- `reproducibility` sprawdza każdą listę niezależnie. Przyjmuje tylko format 1, kompletny i zweryfikowany manifest, znaną decyzję, potwierdzone środowisko oraz zgodne liczby zweryfikowanych pozycji. Dla brakujących powiązań wynik jest ujemny. Ponownie sprawdzić skróty przed wykonaniem. Odróżnić zgodność bitową zarchiwizowanych plików od porównania numerycznego powtórzonej redukcji według tolerancji PI.

## Trwały zapis według ustaleń PI w RT4-131

1. **Producent.** SALSA raportuje faktyczne użycie skanów, parametrów i kalibracji oraz wersję silnika. SSDDR Desktop i Online utrwalają żądanie, rozstrzygnięcia automatu lub operatora, źródła tabel, wersje aplikacji, środowisko, jednostki i wynik. Liczyć skróty z tych samych wejść, które odczytano. Desktop zachowuje pobieranie bieżących tabel i pozwala pobrać dokładną wersję do cache. Online czyta repozytorium serwera. SALSA dostaje jawnie wskazane, zweryfikowane wejścia. W nagłówku FITS przewidzieć pełny SHA-256 każdej użytej tabeli i jej rolę. W manifeście powiązać użycia z wpisami. Po zamknięciu FITS związać dokument z jego SHA i wersją. Przy imporcie zewnętrznym nie uzupełniać luk domysłami.
2. **Przyjęcie.** Archiwum weryfikuje producenta, dozwolone położenia, schemat, skróty, ciągłość wersji i decyzję o produkcie. Zachować oryginalny manifest oraz osobne potwierdzenie wiążące ID dostawcy z archiwalnym ID produktu. Przewidzieć numer formatu, identyfikator wykonania, skrót dokumentu liczony po ustalonej serializacji poza samym dokumentem i odniesienie do poprzedniego dowodu przy korekcie. Zachować stare dokumenty i ich interpretację. Nowa redukcja dostaje nowy produkt nawet przy równej nazwie pliku.
3. **Pliki poza discovery.** PI wskazał `metvar_archive/calibration/` obok `fits_sources/` oraz `metvar_archive/provenance/reductions/` dla pełnych manifestów redukcji. Oba katalogi objąć kopią i próbą odtworzenia. Proponowany układ tabel to `calibration/objects/<sha256>/caltab.dat` oraz `calibration/<teleskop>/<pasmo>/<RRRR-MM-DD>/<id-wpisu>/manifest.json`. Pełny SHA-256 oryginału identyfikuje wersję treści. `calibration_id` identyfikuje wpis z metadanymi, także autorem i opisem zmian w dokumencie. Pozwala to odróżnić kilka zmian dziennie oraz wiele opisów tych samych bajtów. Przy kolizji klucza porównać bajty, przy różnicy zatrzymać zapis. Bez nadpisania, z synchronizacją pliku i katalogu przed publikacją odwołań. RAW może pozostać w repozytorium dostawcy. Chronić też mapowania lokalizacji. Nie przechowywać bajtów w SQLite ani wprowadzać kolejnej bazy.
4. **Kopia i odbudowa.** W [punkcie wspólnej kopii](transactions-and-recovery.md) zachować wszystkie osiągalne dokumenty i artefakty, również historyczne, lokalne RAW oraz wykaz zależności zewnętrznych. Zatrzymać usuwanie obiektów potrzebnych obu katalogom, publikacjom, starszym migawkom i nierozliczonym operacjom. Odtworzyć w izolacji, sprawdzić treść i powiązania od FITS przez manifest do każdej pozycji. Z dokumentów odtworzyć projekcję `archive.db`, przy braku lub błędzie zgłosić lukę i wyłączyć gotowość. Po utracie samego manifestu pokazać historię jako nieznaną, o ile identyfikacja FITS pozostaje pewna. Nie przepisywać polityki ani audytu.
5. **Powrót naukowy.** Dla każdego katalogu uzgodnić zatwierdzoną wersję i przypisaną jej redukcję według właściwego manifestu. Zachować nowsze oryginały, dokumenty i artefakty w historii. Uzgodnić publikacje i cofnięcia z bieżącym `users.db`. Przy brakującym dowodzie wyboru wstrzymać wybór. Brak samego wejścia redukcji raportować osobno. [Procedura operatora](migration-and-rollback.md).

## Dowody z próby syntetycznej

[Zapytania](queries.sql) z części `INTERNAL ONLY` służą operatorowi. [Wynik](results/queries.json) dla `R1-v1` zawiera przykładowe wiersze i plany. Podstawienie parametrów wykonuje [walidator](benchmarks/validate.py).

| Pytanie | Zapytanie i sprawdzony wynik |
|---|---|
| Które RAW i tabele utworzyły dokładny FITS? | `raw_inputs` i `calibration_inputs` po `product` i `digest`. Kolejno sygnał ze skanów 1 i 2 i odniesienie ze skanu 3. Wersje A oraz D pełnią role wzmocnienia i korekty. |
| Które wyniki zależą od danych bajtów? | `artifact_products` po `artifact` równym SHA. B występuje w v2, v3 i v4. Wydanie B-reissued współdzieli z B bajty, nie dziedziczy użyć. Cztery wydania zajmują trzy rekordy artefaktów. |
| Co zmieniono? | `differences` porównuje pary ID i SHA. W v1 → v2 zmienia się A na B przy tej samej nazwie `gain.dat` i nakładającej się ważności. W v2 → v3 zmienia się wyłącznie SALSA, w v2 → v4 tylko parametr `order`. Sprawdzić najpierw obecność obu manifestów. Parametry porównujemy po kluczach kanonicznego obiektu JSON. |
| Co opublikowano z A? | `published_dependencies` po `calibration` równym ID wersji. Praca Paper nadal wskazuje R1-v1 z A po zatwierdzeniu R1-v2 z B. Powiązanie pozostaje także po utracie dostępnej kopii FITS. |
| Czy można ponowić redukcję? | `reproducibility` zwraca osobno `fits_available` i `ready_to_rerun`. Brak, inna suma lub niezweryfikowana A daje 1 i 0 dla v1. V2 z B pozostaje gotowa. Brak RAW, pozycji, potwierdzenia środowiska lub poprawnego manifestu również blokuje gotowość. |

## Manifest analizy

Utrwalić żądany tryb, wersję reguły wyboru, kolejność i dla każdego wkładu skuteczny `catalogue`, `decision_ref`, obserwację, instrument, ID produktu, wersję, SHA, ID redukcji, stan flag, parametry i warunki użycia. Identyfikatory decyzji są odwołaniami do trwałych dokumentów. Użytkownik otrzymuje tylko dozwolony opis wybranego produktu. Do odtworzenia przypiętej listy sprawdzić każdą dokładną wersję i dzisiejsze prawa bez ponownego stosowania reguły wyboru.

W etapie C R1-v1 z historii wskazuje sygnał i odniesienie, A i D oraz Paper z DOI. Wewnętrzna R1-v2 wskazuje te same RAW, B i D oraz zespół A do uzgodnienia współautorstwa. Wymóg ten pozostaje także po udostępnieniu nieopublikowanej v2. Wersja publiczna nie dziedziczy wewnętrznej decyzji ani danych o innych kalibracjach. Identyfikacja użytych bajtów nie uprawnia do ich pobrania.

Dla [#147](https://github.com/dachshund-ncu/rt4-docs/issues/147) zapisać w eksporcie i notebooku dozwolone identyfikatory, SHA, wersje, decyzje, maski i operacje wraz z cytowaniami, kontaktem i obowiązkiem współautorstwa. Odtworzenie analizy na istniejących FITS wymaga tych samych wersji i bieżących uprawnień. Szczegóły wejść redukcji przekazać tylko w zakresie osobnych zgód. W notebooku używać odwołań rozwiązywanych przez uprawnioną usługę, bez ścieżek serwera, tokenów i prywatnych parametrów. Przy odmowie lub braku danych zatrzymać zależny krok i wyjaśnić ograniczenie bez ujawniania chronionych informacji.
