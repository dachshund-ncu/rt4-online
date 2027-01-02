# Publikacja, awarie i odzyskiwanie

Propozycja do oceny. Nie wykonano migracji, odtwarzania Restic ani prób awarii SQLite. [Obecne punkty zatwierdzenia](current-architecture.md) i [procedura przełączenia](migration-and-rollback.md) dotyczą różnych etapów.

## Własność i trwałość

Wszystkie procesy korzystają z jednego resolvera pilota dla `$RT4_ARCHIVE_STATE/db/`, domyślnie `~/.local/state/rt4-pilot/db/` na lokalnym SSD poza drzewem FITS i checkoutem. Katalog należy do konta usługi, tryb 0700, umask 0077 przed utworzeniem. Pliki 0600, w tym `-wal`, `-shm`, `-journal`, kopie robocze, eksporty diagnostyczne i manifesty. Tak samo chronić prywatny katalog tymczasowy procesu i pliki sortowania. Sprawdzać właściciela, typ, tryb, brak dowiązań i obcych składników ścieżki przy otwarciu, przywróceniu oraz w testach z własnym stanem. Odrzucić błędny stan z diagnostyką bez sekretów. Nie zmieniać cudzych uprawnień samoczynnie.

| Baza | Właściciel logiczny | Przywracanie |
|---|---|---|
| `archive.db` | Indeks aktywnej generacji, jej dowody i wynik walidacji | Po rozliczeniu pending można odbudować tylko ten komponent z właściwych FITS, flag, historii, manifestów pochodzenia i odpowiadających reguł |
| `users.db` od #65 | Konta, role, sesje oraz docelowo [polityka i publikacje](access-policy.md) | Osobny wybór kopii, uzgodnienie późniejszych zmian i dezaktywacji, kontrola administratora, nowe identyfikatory sesji i epoka polityki |
| `audit.db` od pierwszych zdarzeń administracyjnych | Trwały ślad operacji, w tym zmian uprawnień i recovery | Odtworzenie w izolacji, scalenie nowszych wpisów po trwałym ID. Konflikt wstrzymuje podmianę, lukę raportować |

W każdej bazie własny `user_version` i minimalna obsługiwana wersja czytnika. Nie otwierać nieznanej nowszej wersji do zapisu. Migracja przy wyłączonych pisarzach i zamkniętych uchwytach po poprawnej kopii, w transakcji z testami integralności i wersją zmienianą razem z DDL. Przy zmianie niekompatybilnej indeks zbudować obok i sprawdzić. Dla baz trwałych wymagane jawne migracje kolejnych wersji i osobny plan odzyskania. Brak pliku nie może niejawnie utworzyć pustych kont lub audytu. Używać `mode=rw` dla istniejącej bazy i odrębnej inicjalizacji.

## Dziennik SQLite i połączenia

Rekomenduję lokalny [WAL](https://www.sqlite.org/wal.html) i `synchronous=FULL`. Migawki odczytu mogą trwać podczas publikacji przez jednego pisarza. Cena to checkpoint, dodatkowe pliki i ograniczenie do jednego hosta. [Tryb rollback](https://www.sqlite.org/isolation.html) upraszcza obsługę obrazów offline, ale końcowy zapis może czekać na czytelników. Porównać w B także DELETE z `synchronous=EXTRA`. [Trwałość synchronizacji](https://www.sqlite.org/pragma.html#pragma_synchronous) ma znaczenie nawet w indeksie pochodnym, bo ostatni commit rozstrzyga los oryginałów.

**Warunek WAL.** Lokalny `sqlite3.sqlite_version` wynosi 3.51.2. Przed włączeniem WAL sprawdzić poprawkę [WAL-reset](https://www.sqlite.org/wal.html) w rzeczywistej bibliotece usługi, np. 3.51.3 lub udokumentowany backport dystrybucji. Sam numer pakietu Python nie wystarcza. Próbę DDL i planów wykonano w pamięci, bez WAL. Bez potwierdzenia poprawki wstrzymać aktywację WAL.

- Otwierać połączenie na operację w wątku, który z niego korzysta, po utworzeniu procesu. Bez współdzielenia kursora, połączeń po fork ani długich transakcji sesji HTTP. Włączyć `foreign_keys=ON` i właściwe synchronous na każdym pisarzu. Sprawdzić wynik ustawienia journal_mode przy inicjalizacji. Propozycja do pomiaru to timeout SQLite 2 s i wspólny termin na blokady. Drugi refresh kończy się BUSY bez kolejki. Krótki retry z limitem tylko po ponownej walidacji operacji idempotentnej. Konflikt rewizji lub bazy daje 409, brak gotowego indeksu 503, bez prób nadpisania nowszego stanu.
- Czytelnik otwiera URI `mode=ro`, ustawia `query_only=ON`. Żywy WAL wymaga dostępu do plików pomocniczych lub możliwości ich utworzenia. Nie używać `immutable=1` na żywej bazie. Zewnętrzny czytelnik bez praw do katalogu może otrzymać wyłącznie zatwierdzony, samodzielny obraz po kontroli zakresu dostępu. Nie dawać użytkownikom surowej bazy.
- Zacząć z automatycznym checkpointem ok. 1000 stron. Mierzyć opóźnienie COMMIT, rozmiar WAL, długość najstarszej migawki, liczbę zajętych prób i różnicę stron logu i checkpointu. W okresach spokoju PASSIVE przez jednego koordynatora. Długie odczyty ograniczyć budżetem i stronicowaniem. Przy narastaniu zaległości ostrzegać i zatrzymać duże zapisy przed brakiem miejsca. TRUNCATE jedynie po wygaszeniu czytelników. Nigdy nie usuwać ręcznie żywego WAL.
- Transakcja `BEGIN` i pierwszy SELECT generacji przypinają [migawkę](https://www.sqlite.org/isolation.html). W niej odczytać ograniczenia, podsumowania lub uporządkowaną listę wybranych produktów, SHA i sidecar. Odczytywać kursorem porcjami. Przy wielkim wyborze zapisać tylko tę listę w prywatnym pliku operacji, zamknąć transakcję przed dekodowaniem i transferem. Wymagać kontroli zasobów. Dla kolejnych stron stosować kursor po MJD i ścieżce z tokenem G. Przy zmianie G zażądać ponownego wyboru.
- Weryfikować nazwy i SHA przez przypięte deskryptory. Współdzielona blokada publikacji przy pobieraniu dowodów, sprawdzenie pending i krótka ponowna kontrola G, list, wersji i uprawnień po przygotowaniu odpowiedzi. Konflikt odrzuca cały wynik. ZIP pobrania przygotować prywatnie przed wydaniem. Istniejące w pełni odczytane rewizje zachowują skład i oryginalną wersję danych. Dostęp sprawdzać oddzielnie, a przyszłe mutacje nigdy nie zapisują według starej wersji.

## Algorytm publikacji

1. Uzgodnić kolejność blokad dla WWW, CLI i harmonogramu. Najpierw wspólna brama operacji (wyłączna na czas maintenance/aktywacji), potem dotychczasowy lock skanu dla zadań skanujących, następnie blokada publikacji w stanie pilota i dopiero transakcja SQLite. Nie zmieniać tożsamości zamków po przeniesieniu bazy do db/. Recovery pod blokadą publikacji nie czeka na wcześniejszy lock. Nie wywoływać sieci ani nie czekać na potwierdzenie użytkownika z blokadą. W trybie tylko do odczytu obecność pending kończy próbę.
2. Przed rozpoczęciem pisarz rozlicza pending. Odczytać G, namespace, tożsamość montowania, polityki, fingerprinty i skróty. Skanować poza transakcją zapisu, porównując porcje ścieżek z indeksem, bez tworzenia w Pythonie pełnego cache. Zmiany, dowody i listę usunięć zachować prywatnie. Dekodować tylko nowe, zmienione i pozbawione ważnego dowodu. Na zmianę YAML powtórzyć klasyfikację również odrzuconych bez ponownego czytania poprawnych FITS. Przeliczać wszystkie dotknięte lokalizacje danego OBJECT, grupy linii, wspólne listy, ostrzeżenia i liczniki. Najpierw porównać wynik z pełnym przeliczeniem.
3. Pod wyłączną blokadą publikacji ponownie sprawdzić dostępność właściwego mount, root, skład, stat i skróty istotnych wejść, także późne dodatki, flagi, historię, schemat, wersję rejestru, reguły i oczekiwane G. Dla mutacji także wybrane ścieżki, oryginały, uprawnienia, potwierdzenie i rewizję. Zmiana oznacza przerwanie lub nowy przegląd. Zewnętrzni autorzy muszą używać tej samej koordynacji albo pracować w uzgodnionym oknie bez publikacji. Żadne porównanie stat nie blokuje obcej zmiany tuż po kontroli.
4. Jeżeli po walidacji brak różnicy, pozostawić G i wiersze bez zmian. Czas przebiegu, ponowną weryfikację raportu i wynik monitoringu zapisać poza generacją. W przeciwnym razie `BEGIN IMMEDIATE`, sprawdzenie G, zastosowanie przygotowanej różnicy i walidacja w tej samej transakcji. Na końcu wykonać warunkową zamianę wiersza, sprawdzić dokładnie jedną zmianę i dopiero wtedy COMMIT. Pierwszą generację wprowadzić przez pojedynczy INSERT do pustej, sprawdzonej bazy.

```sql
UPDATE generation SET token=:next, parent_token=:base, transaction_id=:tx,
    published_utc=:utc, registry_digest=:registry, identification_policy=:policy,
    spectral_policy=:spectral, decoder_version=:decoder,
    provenance_json=:provenance, validation_json=:validation
WHERE singleton=1 AND token=:base AND root_identity=:root;
```

5. Token jest losowy, nigdy ponownie używany po odbudowie ani rollbacku. Po commit unieważnić podsumowania, inventory importu, stemple WWW i raporty powiązane z G. Każdy proces porównuje token przy kolejnej operacji. Po odświeżeniu pilota wygenerować lub zweryfikować raport powiązany z nowymi dowodami. Błąd raportu blokuje normalizację, nie uzasadnia cofnięcia dokonanego zapisu.
6. Pełną odbudowę przygotować w odrębnym prywatnym obrazie z odczytu źródłowego. Po sprawdzeniu wejść i bazowego tokenu przełączyć dopiero w oknie bez otwartych połączeń, po checkpointach i weryfikacji kopii. Nigdy nie podmieniać głównego pliku bazy otwartej w WAL. [Sekwencja operatora](migration-and-rollback.md).

## Jedna transakcja logiczna z systemem plików

Rozszerzyć format istniejących pending o backend, schemat, oczekiwane G i planowany token, zachować tx, root, politykę, wersję rejestru, listę celów, poprzednie i nowe skróty, tryby oraz dowody inode. Zapisywać atomowo z fsync pliku i katalogu. Zakończenie operacji zapisać w dotychczasowym outcome, potem usunąć pending i zsynchronizować katalog. Nie tworzyć tabeli równoległej historii. `generation.transaction_id` to ostatni dowód zatwierdzenia. Dopóki pending istnieje, **żaden kolejny pisarz nie może go przesłonić**. Starsze dzienniki rozliczać wyłącznie z macierzystym ZIP i właściwym kodem przed przełączeniem.

- **Import addytywny.** Walidacja partii, listy przed plikami, prywatne inody, trwały checkpoint przed linkami po maksymalnie 64. Po przerwaniu zidentyfikować przeżyłe linki po katalogu, inode i SHA, uzgodnić listy i zachować dopisane FITS. Dokończyć jedną publikację potwierdzonego podzbioru, raportować brakujące i osierocone cele. Usuwać tylko własne niezmienione osierocone listy i puste katalogi zgodnie z obecnym protokołem. Nie usuwać dodanych oryginałów.
- **Podmiana, przyszła trwała rotacja, normalizacja i restore.** W `index.zip.versions/<tx>` zsynchronizować oryginały i manifest z dowodami, operatorem i parametrami. Zachować ścieżkę, uprawnienia i listy. Po pending wykonać warunkowe zamiany z fsync katalogów. Przed commit walidować wynik całego planu. Jeśli head nadal jest bazą, odtworzyć wszystkie zamienione oryginały po sprawdzeniu skrótów. Przy zgodnym tx i nowym tokenie potwierdzić efekt oraz outcome. Restore podlega temu samemu protokołowi. Zachować ograniczenia historycznego przeglądu.
- **Flagi.** Zweryfikować zakres, wszystkie wystąpienia i pełny inwentarz pasma. Zapisać w pending poprzednie bajty lub brak pliku, tryb i nowe skróty. Po trwałej wymianie list zatwierdzić także zmiany innych grup z tej samej listy. Przy starym head przywrócić poprzedni stan tylko przy zgodności dowodów. Zachować niedopasowane wiersze i zakończenia linii.
- **MOLECULE.** Sprawdzić aktualność kompletnego manifestu, jego digest i status wybranych celów. Uwzględnić wszystkie zmieniane HDU, także pustą etykietę w jednym i konflikt w innym. Zachować osobną zgodę dla konfliktu linii. Nie modyfikować osi, REST, czasu, próbek, RT4TUNE ani strojenia. Po operacji wygenerować nowy raport.

## Macierz wstrzyknięć awarii do wykonania w B

| Przerwanie lub błąd | Zachowanie i próba po restarcie |
|---|---|
| Przed zmianami plików, przed COMMIT | SQLite wycofuje transakcję. Przy zgodnym starym head rozliczyć niedokonany plan, usunąć wyłącznie własne pliki robocze. Odczyt G i sum bez zmian |
| Po zmianie części plików, przed COMMIT | Wykluczyć nowych czytelników źródeł. Podmiany i flagi cofnąć według pending, import rozliczyć w przód. Przerwać również w czasie recovery, drugie podejście musi być idempotentne |
| Po COMMIT przed outcome, unieważnieniem cache lub usunięciem pending | Ponownie otworzyć bazę, potwierdzić zgodne tx, token i bajty, domknąć bez kolejnej publikacji. Usunąć nieaktualne pochodne |
| Błąd I/O lub brak miejsca, także niepewny wynik COMMIT | Zapewnić zapas na backup, WAL, kopie i cofnięcie. Nie uznawać wyjątku za dowód rollbacku. Po zwolnieniu miejsca ponownie ustalić head i tx. Niezgodność zatrzymuje zapisy i wydawanie zmiennych danych |
| Brak lub podmiana mount, nagle puste drzewo | Odrzucić skan przed publikacją. Sprawdzić identyfikator woluminu, kontrolną ścieżkę, prawa i poprzednie liczby. Nie publikować masowego usunięcia. Zamknąć odczyty wymagające plików |
| Baza uszkodzona lub zaginiona | Zabezpieczyć komplet bazy z WAL i dowodami. Bez pending odbudować w izolacji. Przy pending i braku rozstrzygającego head nie zgadywać z samego drzewa. Operator uzgadnia dowody z kopią, outcome i oryginałami przed wznowieniem |
| Przerwana migracja lub zmiana backendu | Sprawdzić wersję, marker przełączenia i integralność. Wybrać poprzedni kompletny zestaw albo zweryfikowany nowy. Do rozstrzygnięcia żaden proces nie otwiera ruchu |
| Dwóch pisarzy, nieaktualny plan lub odebrana zgoda | BUSY albo konflikt przed zapisem. Po przygotowaniu plików obowiązuje zwykłe recovery. Sprawdzić brak utraconego zapisu i brak podwójnego tx |
| Odtworzona kopia | Izolacja i walidacja manifestu, osobna odbudowa indeksu, nowy token, ponowna kontrola widoczności. Konta, cofnięcia i najnowszy audyt pozostają |
| Starszy lub sprzeczny pending, zmienione zewnętrznie bajty | Zachować dowody, odmówić publikacji i automatycznego kasowania. Użyć właściwej wersji programu, polityki i indeksu. Wymagać jawnego wyjaśnienia rozbieżności |

## Wspólny punkt kopii

Rozszerzyć [#41](https://github.com/dachshund-ncu/rt4-docs/issues/41) według [#120](https://github.com/dachshund-ncu/rt4-docs/issues/120) od wdrożenia każdej bazy. Przez wspólną bramę wstrzymać pisarzy wszystkich komponentów, opróżnić kolejki i pending, ustalić G, wersję praw i ostatni uzgodniony identyfikator audytu. Skopiować lokalnie dane, historię, konfigurację, środowisko i rejestr oraz wykonać dla każdej bazy osobne [Connection.backup](https://docs.python.org/3.13/library/sqlite3.html#sqlite3.Connection.backup) do prywatnego samodzielnego obrazu. Trzy kopie bez bariery nie wyznaczają wspólnej chwili. Kopiowanie samego pliku głównego pomija WAL. Po sprawdzeniu punktu odcięcia zwolnić blokady przed siecią i szyfrowanym Restic.

Manifest zawiera skład, UTC, wersje schematów i oprogramowania, G, punkty odcięcia, rozmiary, SHA, UID/GID i tryby. Odróżnić historyczny brak komponentu od niepełnej kopii. Nie ogłaszać sukcesu przy różnicy. Sprzątać prywatne kopie po zakończeniu. Zachować retencję ostatniej sprawdzonej kopii, ochronę repozytorium i raporty świeżości. W `restore-test` na osobnym celu zweryfikować sumy i kompletność, `integrity_check`, `foreign_key_check`, uprawnienia, historię, zgodność z pełną odbudową, role, cofnięcia i próbki widm. Raportować osobno stan każdego komponentu, wiek odtworzonego punktu i czas odzyskania.

Rollback naukowy [#121](https://github.com/dachshund-ncu/rt4-docs/issues/121) zachowuje bieżące users.db, audit.db i sekrety. Przed podmianą dowolnej bazy zamknąć wszystkie jej połączenia, odseparować poprzedni komplet plików pomocniczych. Awaryjne odzyskanie users.db wymaga niezależnej decyzji, unieważnienia wszystkich odtworzonych sesji i potwierdzenia późniejszych zmian praw. Przy nieznanych cofnięciach odmawiać odczytu objętego polityką i zapisu. Historię operacji odzyskiwania dopisać do aktualnego dziennika.
