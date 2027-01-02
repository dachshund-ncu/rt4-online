# Decyzje dla PI

**Rekomendacja fazy A** — dopuścić po przeglądzie budowę i porównanie drugiego indeksu na kopii. Zachować ZIP jako aktywny aż do odrębnego odbioru B. Pomiar samego ZIP nie wykazuje przewagi SQLite.

## Przed rozpoczęciem B

| Decyzja | Proponuję | Skutek lub koszt |
|---|---|---|
| Granica projektu | Standardowe sqlite3, jeden bieżący obraz, małe transakcje różnicowe, jawny token generacji | Czytelnik nie odtworzy dawnego stanu po samym numerze G. Potrzeba wersji produktu, oryginałów i manifestu selekcji |
| Klucze dla RT4 | Pozostawić dotychczasowe ID zbiorów i UUID sesji. Zatwierdzić namespace kolekcji oraz klucz zastępczy z pierwszego oryginału i ścieżki | Brak ciągłości wymaga decyzji człowieka. Uzgodnić obsługę przeniesień, historycznych wyjątków i g45p47/g45p47a poza zmianą silnika |
| Wybór naukowy | Jeden zatwierdzony produkt na obserwację w całej generacji live, jedna wskazana kopia. Zatwierdzić pierwszy wykaz RT4 oraz sposób utrwalania i cofania decyzji | Brak decyzji i sprzeczne flagi wymagają oceny. Prywatna korekta może usunąć punkt z katalogu gościa. Pozostaje jawne pobranie dostępnej opublikowanej wersji według aktualnych praw |
| Dowody redukcji | Przyjąć [rozdzielenie produktu, wykonania, wejść i wersji tabel](reduction-provenance.md), manifesty poza indeksem, jawny stan nieznany dla starszych danych | Można zachować dostęp do oryginału bez deklaracji odtwarzalności. B nie wymaga wdrożenia magazynu tabel ani zmian w reduktorach |
| Spójność zapisu | WAL z FULL po potwierdzeniu poprawki, jeden punkt commit, rozszerzenie obecnych pending i historii, blokada niejednoznacznego odzyskania | Koszt checkpointów i dodatkowej przestrzeni. Dla brakującego dowodu tx potrzebny operator. Zweryfikować lokalny SSD, wersję SQLite i obsługę fsync z administratorem |
| Własność polityki | Trwałe zgody, publikacje, kontakty, członkostwa i wyjątki w users.db, zdarzenia w audit.db. Bez czwartej bazy | Zmiany polityki wpływają na kopie kont. Po awarii wymagają sprawdzenia późniejszych cofnięć |
| Kryterium korzyści | Przed porównaniem wybrać priorytet opóźnienia pierwszego odczytu po publikacji oraz pamięci i liczby zapisanych bajtów przy imporcie. Kontrolować też koszt Open, refresh bez zmian i skanu pełnego | Uzgodnić z PI minimalną poprawę i dopuszczalny rozrzut. Nie ustalać progu po zobaczeniu wyników |

## Do rozstrzygnięcia w RT4-131

PI zatwierdził odrębny zakres [#150](https://github.com/dachshund-ncu/rt4-docs/issues/150). Przed B wystarczy uzgodnić granice powyższego modelu. Do RT4-131 odłożyć format i wersjonowanie manifestu wymienianego z SALSĄ i obiema wersjami SSDDR, reguły identyfikacji skanów, adres i retencję artefaktów, odpowiedzialność za zdalne RAW, odtwarzanie środowiska oraz tolerancje porównania powtórzonych redukcji. Potwierdzić sposób udostępniania dozwolonych szczegółów w #146 i #147. Obecna zasada dla X z #114 pozostaje w mocy.

## Przed uruchomieniem lub współdzieleniem

- Z administratorem uzgodnić okno bez pisarzy, dostępność lokalnego woluminu, zapas na historię, WAL i odbudowę, retencję, dopuszczalną utratę danych i czas odtworzenia. Potwierdzić właściciela, 0700/0600, odbiorcę alarmów oraz zachowanie po braku miejsca lub utracie montowania.
- Zatwierdzić listę dotychczasowych publicznych wersji i zasady wyjątków. Z zespołami ustalić zakres M2O, terminy i warunki embargo, osoby uprawnione do zatwierdzania oraz kontakty do uzgodnień współautorstwa. Odczyt i użycie naukowe pozostają oddzielne.
- Uzgodnić propozycję objęcia **całego widma opublikowanej epoki** dostępem publicznym. Osobno określić sposób traktowania późniejszych redukcji. Bez zatwierdzenia nie przenosić publikacji na inne kanały, produkty, instrumenty lub epoki.
- W #25 zweryfikować pola, identyfikatory dostawców, niepewności, definicje czasu, REST, polaryzacje i kalibracje na danych kontrolnych. Nie otwierać prywatnych dostaw przed serwerową kontrolą wszystkich ścieżek w #65/#146.
- Po B8 podjąć osobną decyzję o domyślnym silniku. Wymagać braku niewyjaśnionych rozbieżności, zgodności praw i nauki, udanego recovery, zweryfikowanej kopii oraz powrotu do świeżego ZIP po zmianach. Zgoda na architekturę nie upoważnia do aktywacji ani wdrożenia.
