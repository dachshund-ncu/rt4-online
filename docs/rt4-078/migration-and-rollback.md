# Przejście i powrót bez sudo

**Projekt procedury B do zatwierdzenia.** Poniższe polecenia z grupą `index` jeszcze nie istnieją. Nie wykonywać na działającej instalacji. W A nie instalowano usług, harmonogramów, baz ani konfiguracji. Najpierw cała próba na lokalnej, odizolowanej kopii jako użytkownik pilota. Wdrożenie na Dachstudzie wymaga odrębnej decyzji.

## Stan początkowy

Zachować jeden resolver stanu i konfiguracji z [pilota](../dachstud-pilot.md) dla launchera, modułu, polecenia z wheel, CLI, WWW i timerów. Nie wiązać działania z nazwą checkoutu. Przed aktualizacją zapisać rewizję Online, SALSY, środowisko Python 3.13, wersję SQLite, schemat i polityki ZIP, digest YAML, źródło konfiguracji, root, zakres włączonych ID, właściciela, tryby, sieć, status operacji i liczniki. Trzymać ten rejestr prywatnie. [#1](https://github.com/dachshund-ncu/rt4-docs/issues/1) wymaga zweryfikowania faktycznego inwentarza. Lokalny wynik nie potwierdza stanu serwera.

Rozliczyć wcześniejsze pending w ich oryginalnym trybie. Brakujący dowód, niepełna historia lub nieznana wersja blokują dalsze kroki. Zachować oryginalny ZIP, ewentualne `index.zip.history`, całe `index.zip.versions/` i listy. Starszy v1 najpierw obsłużyć w zgodnej wersji na osobnej kopii, potwierdzić przejście do v2, zachować jego własny plan powrotu. Nie przepuszczać v1 przez ścieżkę odzyskiwania SQLite.

## Proponowany przebieg

| Krok | Warunek, działanie i wynik |
|---|---|
| 1. Kontrola | `./start_archive.sh status`, `history`, `maintenance status` i proponowane `index check`. Sprawdzić jednoznaczność backendu, tożsamość montowania, wolne miejsce, blokady, kompletność raportów i brak pending. Operator uzgadnia okno i blokuje kolidujące zadania. |
| 2. Punkt powrotu | Przy skonfigurowanym Restic wykonać `maintenance backup`, `maintenance verify` i `maintenance restore-test --snapshot ID`. Wymagać udokumentowanego, odtwarzalnego punktu przed aktywacją. Rozróżnić DISABLED, brak pomiaru, ostrzeżenie i sukces. Nie zastępować istniejącej konfiguracji ani nie instalować timerów. |
| 3. Budowa obok | `index build --backend sqlite --shadow` tworzy prywatny obraz w db/ z tego samego ustabilizowanego inwentarza i polityki. ZIP pozostaje jedynym potwierdzeniem zapisu. Zanotować bazę, moment i skróty. Zmiana wejść unieważnia porównanie. |
| 4. Walidacja | `index compare` i `index status` porównują semantykę. W trybie shadow po publikacji ZIP odświeżać kandydatkę pod wspólnymi blokadami lub unieważnić wynik, jeśli ZIP się zmienił. Oba czytniki przetwarzają ten sam wybór, odpowiedź pochodzi z aktywnego. Nie wykonywać dwa razy importu, zamiany ani zapisu flag. |
| 5. Próba odbiorowa | Pełny [plan regresji](implementation-plan.md), porównanie kosztów, backup i odtworzenie obu formatów, kontrolowany test powrotu po zapisach. Wynik do PI. Bez decyzji pozostawić ZIP. |
| 6. Aktywacja po zgodzie | `index activate --backend sqlite --expect TOKEN` w oknie serwisowym. Zatrzymać przyjmowanie nowych zadań, opróżnić operacje i zamknąć połączenia, sprawdzić G, bieżącą zgodność i kopię. Zamrozić oryginalny ZIP pod kontrolą sum. Zmienić wyłącznie wskaźnik aktywnego backendu po walidacji. Zacząć z zamkniętymi zapisami. |
| 7. Kontrola działania | `start`, `status`, `index status`, próbki Open i Download, odmowa starej mutacji, `refresh` dwa razy przy stabilnym wejściu. Ostatni refresh bez publikacji. Po sukcesie dopuścić zapisy z tymi samymi ograniczeniami i przywrócić uzgodniony harmonogram. Monitorować błędy, BUSY, czas skanu, dekodowania, raportu, WAL, checkpointy, RSS, p95 i pierwszy odczyt nowej wersji. |

**Wskaźnik aktywacji.** Proponowany prywatny plik sterujący w stanie zawiera backend, wersję formatu i identyfikator epoki przełączenia. Zapisywać przez staging, fsync, rename i fsync katalogu. Przy pierwszym braku wskaźnika dopuścić wyłącznie zweryfikowany stary układ ZIP, gdy nie ma śladów rozpoczętej aktywacji. Nie przechodzić automatycznie na starszy ZIP po błędzie SQLite. Przy przerwanej zmianie trwały znacznik zawiera poprzedni i docelowy komplet, krok oraz skróty. Wznowienie przed uruchomieniem serwera i harmonogramu potwierdza jeden kompletny zestaw albo blokuje start. To stan bieżącej operacji administracyjnej, nie druga historia produktów.

**Sesje.** Zwykła publikacja zachowuje załadowane dane. Przełączenie wymagające restartu pilota wymaga uzgodnionego okna, zakończenia aktywnych redukcji i eksportu pracy sesyjnej. Nie obiecywać migracji workspace między procesami. Przed aktualizacją powiadomić operatora o otwartych sesjach, nie zatrzymywać ich w tle. Pinned działa po staremu. Zachować niezależność Upload, SSDDR i lokalnej pracy viewera.

## Odtworzenie wyboru przy pierwszej budowie

Na kopii zestawić inwentarz fizyczny z historią i zamkniętym wykazem zatwierdzeń. Osobno porównać liczby plików, wersji, wybranych obserwacji, uprawnionych oryginałów i wejść do Open. Każdą różnicę względem ZIP wyjaśnić. Przypisanie dwóch ścieżek do jednego produktu wymaga dowodu. Gdy brakuje podstawy zatwierdzenia, zatrzymać wybór do oceny. Nie otwierać ruchu po niewyjaśnionej utracie pozycji.

Sprawdzić odtworzenie ID i SHA oryginałów dostępnych przez publikacje, jawnych decyzji i przypisanych kopii wraz z flagami. Odwzorować dostępne [manifesty redukcji](reduction-provenance.md). Wcześniejszy FITS bez manifestu może zachować dostępność z nieznaną proweniencją. Późniejsze wydania tabel i obecna konfiguracja nie uzupełniają historii.

## Powrót do ZIP po zapisach

1. Na kopii po aktywacji wykonać import, zmianę flag, podmianę i normalizację. Zachować G, wykaz produktów z SHA, flagi, historię, prawa i próbki eksportów. Zatrzymać kolejne mutacje i rozliczyć pending **w aktywnym backendzie**. Wykonać sprawdzoną kopię przed powrotem.
2. `index build --backend zip --shadow` tworzy **świeży ZIP v2** w oddzielnym celu poza discovery z bieżących FITS, flag i zatwierdzonego rejestru. Wymusić pełny skan bez starego cache. Zachować `index.zip.versions/` i `index.zip.history` pod dotychczasowymi nazwami. Nie zmieniać pierwotnego egzemplarza archiwalnego. Zweryfikować zgodność ze starszym czytnikiem i obsługę nowych formatów historii. Zachować również decyzje wyboru i manifesty poza ZIP. Jeżeli starszy czytnik dubluje pomiar, ujawnia wersję prywatną, nie zapewnia wymaganego dostępu do opublikowanych oryginałów lub nie rozumie dziennika, zablokować powrót do tej wersji programu.
3. `index compare` sprawdza aktualny skład, politykę, próbki, listy i eksporty. `index activate --backend zip --expect TOKEN` publikuje przygotowany ZIP atomowo w docelowej lokalizacji i przełącza wskaźnik pod blokadą. Wygasić stare stemple oraz linki. Raport MOLECULE odtworzyć dla nowej generacji, potem sprawdzić odczyt, drugi skan i odmowę starych zapisów.
4. Przy błędzie przed otwarciem zapisów wrócić do ostatniego spójnego backendu ze zweryfikowanym drzewem. Po dopuszczeniu zapisów ponownie odbudować docelowy indeks z aktualnych danych. Nigdy nie odtwarzać dawnego ZIP nad późniejszymi importami. Wymiana formatu indeksu nie oznacza cofnięcia obserwacji.

## Osobny rollback naukowy ze snapshotu

Zgodnie z [#121](https://github.com/dachshund-ncu/rt4-docs/issues/121) późniejsza operacja wybiera zweryfikowany snapshot i wykonuje zabezpieczającą kopię bieżącego kompletu. Odtworzyć w izolacji FITS, listy, wszystkie wersje, manifesty pochodzenia i właściwy rejestr. Odbudować wyłącznie indeks, także dla historycznego snapshotu ZIP. Zweryfikować semantykę, aktualne powiązania praw i odczyt widm. Porównać skuteczny zakres odbiorców przed i po według [aktualnej polityki](access-policy.md). Każde nieuzgodnione rozszerzenie blokuje przełączenie. Przy zmianie położenia zachować historyczne ścieżki w dowodach i jawne mapowanie root. Po przygotowaniu docelowej lokalizacji sprawdzić ponownie fingerprinty, nie przenosić ich w ciemno między urządzeniami.

W zamkniętym oknie z trwałym znacznikiem przełączyć drzewo, właściwy rejestr i odpowiadający mu indeks. Nie zakładać jednego rename pomiędzy woluminami. Każdy element przygotować na jego woluminie i zachować poprzedni zestaw do potwierdzenia. Dopóki walidacja całej wersji nie przejdzie, nie uruchamiać odczytów ani pisarzy. Przy błędzie przywrócić komplet poprzedni. Pozostawić bieżące `users.db`, `audit.db`, sekrety i pozostałe zasoby stanu. Sprawdzić odmowę cofniętego prawa, zachowanie nowych wpisów audytowych i możliwość odwrócenia operacji. Odnotować oba identyfikatory, operatora, czas, próby i wynik w aktualnym audycie.

Przywrócenie dawnego wyboru to nowa decyzja i nowy token G. Zachować też wersje przyjęte po dacie migawki, ich oryginały i zależności w zabezpieczonej historii. Uzgodnić bieżące publikacje z pełnym wykazem, aby nie zgubić odwołań do późniejszych produktów. W razie niemożności zachowania uzgodnionego dostępu zatrzymać aktywację. Zweryfikować wybrany produkt i rzeczywiste powiązania RAW oraz tabel według tamtego manifestu, ze stanami weryfikacji ustalonymi dziś. Nowy brak wejścia raportować jako ograniczenie powtórzenia redukcji.

[Próba A](benchmarks/validate.py) przywraca jedynie obraz syntetycznego `main` przez `Connection.backup`. Po zmianie R1-v1 na prywatną v2 i cofnięciach wraca v1 z tabelą A. Przyłączona atrapa polityki nadal odmawia dawnych grantów. To sprawdza rozdział baz. Próby na plikach naukowych, zachowanie nowszych artefaktów i odzyskiwanie po awarii pozostają przedmiotem późniejszego odbioru.
