# Dostęp do obserwacji i warunki użycia

Projekt dla [#146](https://github.com/dachshund-ncu/rt4-docs/issues/146), [#65](https://github.com/dachshund-ncu/rt4-docs/issues/65) i [#147](https://github.com/dachshund-ncu/rt4-docs/issues/147). [Atrapa polityki](benchmarks/policy-fixture.sql) działa w pamięci. Indeks testujemy w pamięci i w pustym pliku na danych syntetycznych. W aplikacji nie dodano kont ani mechanizmu autoryzacji.

## Trzy niezależne decyzje

1. **Operacja.** Dziś zachować profil sieci, hosty, dozwolone zbiory i CIDR, osobne przełączniki uploadu, replacement i flag, kontrolę sesji, CSRF, rewizji i limitów. Trwała rotacja nadal zamknięta dla WWW. W #65 gość jest niezalogowany, `archive_user` czyta dostępne dane, `data_admin` i `archive_admin` dodatkowo mogą wykonywać zatwierdzone mutacje danych. Tylko `archive_admin` zarządza kontami, operacjami administracyjnymi i rollbackiem. Sprawdzać rolę przy potwierdzeniu, także po zmianie w aktywnej sesji. Rola sama nie udostępnia prywatnych widm.
2. **Odczyt.** Najpierw obowiązują dostępność zbioru i uprawnienia instancji. W ich obrębie odczyt konkretnej wersji wymaga potwierdzonego powiązania. Opublikowane dane są publiczne również dla gościa. Aktywny członek M2O ma odczyt wszystkich pomiarów objętych jego umową. Zespół właściciela, członkostwo wskazanego projektu i ważny grant to osobne podstawy. Cofnięcie jednej nie wyłącza innej ważnej podstawy. Nieznana polityka lub niezgodność kluczy wyklucza rekord.
3. **Użycie naukowe.** Dla opublikowanych danych wskazać źródło i publikacje. Użycie jakiejkolwiek nieopublikowanej epoki wymaga **współautorstwa zgodnie z ustaleniami odpowiedzialnego zespołu**. Sama atrybucja ani cytowanie nie wystarczają. Dotyczy też członków M2O i produktów mieszanych. Udostępnienie po embargu bez publikacji nie znosi tego wymogu.

## Właściciel trwałych relacji

Rekomenduję `users.db`. Konto, stan sesji, członkostwo i cofnięcie można tam zmienić razem, zwiększając trwałą wersję polityki. Kosztem jest wspólne odzyskiwanie danych kont i zgód oraz konieczność uzgadniania identyfikatorów między bazami. `archive.db` zawiera wyłącznie odbudowywalną projekcję pochodzenia. Utrata indeksu nie może wyzerować wyjątków. `audit.db` przechowuje ślad decyzji, osobę, przedmiot, czas, uzasadnienie i wynik, w tym odmowy. Wyprowadzanie aktywnych praw z replay logu byłoby zależne od retencji i kompletności odzyskanego logu. Czwarta baza wymagałaby kolejnych uzgodnień kopii bez wykazanej korzyści.

```mermaid
erDiagram
    ACCOUNT ||--o{ MEMBERSHIP : "zespół, projekt lub umowa"
    ACCOUNT ||--o{ PERMISSION : "jawna zgoda"
    ACCOUNT ||--o{ INPUT_PERMISSION : "osobna zgoda na wejście"
    BINDING ||--o{ INPUT_PERMISSION : "produkt, rodzaj, ID i SHA wejścia"
    RESPONSIBLE ||--o{ BINDING : "zgoda zespołu"
    BINDING ||--o{ PERMISSION : "konkretny produkt"
    BINDING ||--o{ PUBLISHED_PRODUCT : "epoka i zakres"
    PUBLICATION ||--o{ PUBLISHED_PRODUCT : "DOI lub ID pracy"
    BINDING {
        text product_id PK
        text version_key
        text sha256
        text obs_id
        text telescope_id
        text owner FK
        text scope
        text project_id
        text agreement
        text release_utc
    }
```

W trwałej wersji utrzymywać słowniki zespołów z kontaktem naukowym, projektów i wersji umów, ważność członkostw i grantów od/do w UTC, źródło zatwierdzenia, czas cofnięcia, stan embargo i identyfikator reguły. Dla wielu projektów i umów zastosować relacje wiele do wielu. Wyjątki wiązać z konkretnym produktem. Domyślna reguła kolekcji może jedynie przygotować listę do zatwierdzenia. Rozwinąć ją do zamkniętej listy pomiarów. Wyjątek ograniczający ma pierwszeństwo przed automatycznym przypisaniem. Zmiana odpowiedzialności lub sprzeczne decyzje wymagają wyjaśnienia przed udostępnieniem.

`binding` chroni obserwację, teleskop, ID produktu, klucz wersji i SHA. Sprawdzać wszystkie składniki przy odczycie, bez FK między bazami. Publikacja wiąże ten klucz z ID pracy, DOI jeśli nadano, zakresem, akceptacją i ewentualnym odniesieniem do opisanego przedziału. Nie rozszerzać widoczności na podstawie źródła, daty, równego MJD, linii ani innego teleskopu. Nowy pomiar, poprawka albo rollback do starszego produktu bez bieżącej zgody nie dziedziczy praw.

**Do uzgodnienia z zespołem** pozostaje propozycja PI, aby dla każdej objętej publikacją epoki publiczne było całe widmo, również kanały poza analizowanym zakresem. Symulacja zakłada zatwierdzone `full` wyłącznie dla R1-v1. Przy samym `interval` brak automatycznego udostępnienia pełnego FITS. Węższa polityka wymagałaby osobnej kontrolowanej reprezentacji opublikowanego fragmentu przed uruchomieniem. Nie zakładać możliwości bezpiecznego ograniczenia dostępu samym kadrowaniem wykresu.

**Ochrona przed poszerzeniem dostępu po rollbacku.** Przed przełączeniem porównać zakresy uprawnień do poszczególnych wersji według dzisiejszych reguł. Starszy produkt z dawnym publicznym oznaczeniem nie może automatycznie zastąpić wersji o węższym zakresie. Zablokować przełączenie przy nieudowodnionej ciągłości lub nowym zakresie odbiorców do osobnego rozstrzygnięcia przez właściciela. Nie przenosić starych grantów ze snapshotu. Przykładowo po cofnięciu grantu R2 i odtworzeniu dawnego drzewa współpracownik nadal widzi tylko R1. Jeśli stary produkt nie ma powiązania, pozostaje niewidoczny również dla gościa.

Wcześniejsze publicznie udostępnione wersje zinwentaryzować i zatwierdzić jawnie jako baseline. Porównać listę i liczniki gościa przed uruchomieniem polityk. Nie oznaczać całego przyszłego katalogu jako publicznego. Do wdrożenia egzekwowania praw przyjmować wyłącznie materiał dopuszczony do obecnego profilu pilota. Nowe prywatne dostawy pozostają poza discovery. Nie otwierać starej usługi ZIP na takim materiale bez równoważnych zabezpieczeń.

## Którędy przechodzi odczyt

Pierwotne `open` i `downloads` zaczynały od pełnego spisu plików. Również wyszukiwanie i grupowanie mogły ujawnić istnienie cudzych zbiorów. [Prototyp](benchmarks/policy-fixture.sql) rozdziela teraz trzy poziomy. Serwer ustala aktora, czas UTC i listę `enabled_dataset`. Każda operacja używa własnego kontekstu. Brak uprawnionej pozycji i błędny identyfikator mają taki sam wynik dla odbiorcy.

| Relacja | Dopuszczenie | [Zapytania](queries.sql) |
|---|---|---|
| `authorized_product` | Dostępna kopia, włączony zbiór, zgodny `binding`, aktualny grant, członkostwo lub podstawa publiczna. Status wycofania powiązania ma pierwszeństwo. | `direct_fits` zwraca jedynie ID i SHA. `historical` wymaga też pomiaru, instrumentu i wersji, opcjonalnie wskazanej pracy. Działają także dla wersji zachowanych tylko w historii. |
| `visible` | Przecięcie powyższych praw z zatwierdzonym wyborem i wskazaniem kopii live. | `discovery` z paginacją, `groups`, `search`, `alias`, `metadata`, `by_source`, `without_hartrao`, `telescope`, `counts` i `downloads`. `open` dodatkowo pomija wykluczone. |
| `scientific_point` | Tylko niewykluczone pozycje `visible` z dozwolonym opisem redukcji i warunkami wykorzystania. | `series`, `simultaneous`, `common_line` i `export`. Do obliczeń trafiają wyłącznie te wejścia. |

Po zatwierdzeniu prywatnej R1-v2 gość nie otrzymuje żadnej pozycji R1 w bieżącym katalogu. Z odnośnika Paper nadal pobiera R1-v1, dopóki pozwalają na to prawa, zakres instancji i dostępność oryginału. Nie sygnalizować istnienia wersji prywatnej. Brak oryginału kończy próbę odtworzenia. Nie szukać w zamian pierwszej dostępnej wersji. Nawet właściciel widzący obie wersje dostaje jeden domyślny punkt.

`raw_access` i `calibration_access` wymagają dodatkowej, aktywnej zgody na wskazany rodzaj, ID i SHA wejścia tego konkretnego produktu. Sprawdzają przynależność do redukcji i weryfikację wejścia. Publiczny odczyt FITS ani członkostwo w zespole właściciela nie dają tych zgód. Wspólny artefakt nie ujawnia innych wersji. [Zasady eksportu proweniencji](reduction-provenance.md).

**Wyłącznie wewnętrzne** są `member`, `bound_product`, diagnostyka G, kontrola powtórzeń, podmian, kolejka oceny i pełne zależności redukcji z części `INTERNAL ONLY`. Klient nie wybiera SQL. Nie zwracać ścieżek, surowych list, prywatnego JSON, dowodów, historii ani nieprzefiltrowanych wyników. Prototyp symuluje jeden projekt i jedną umowę w powiązaniu. Widoki TEMP nie są zabezpieczeniem przed użytkownikiem z dostępem do bazy.

## Próba widoczności

Dwa fikcyjne zespoły obserwują Cep A w CH3OH 6668. A odpowiada za R1 i R2 w RT4, B za J1/J2 w iMet i H1/H2 w HartRAO. Opublikowano R1-v1. R1, H1 i J1 mają to samo MJD. Umowa M2O obejmuje H1, J1 i późniejszą R2. H1 jest dostępna też projektowi P. H2 jest prywatna i oflagowana. J2 ma zatwierdzoną datę publicznego odczytu od 2028-01-01 UTC. R3 to nowa epoka bez polityki. Poza tabelą jest testowa X1 z innego pasma i źródła, również bez zgody. R1 ma dwie kopie v1 i prywatną korektę v2.

| Stan na 2027-01-02 UTC | R1 | J1 | H1 | R2 | H2 | J2 | R3 | Open / pobranie |
|---|---|---|---|---|---|---|---|---|
| Gość lub konto bez grantów | ✓ | — | — | — | — | — | — | 1 / 1 |
| Członek A | ✓ | — | — | ✓ | — | — | — | 2 / 2 |
| Członek B | ✓ | ✓ | ✓ | — | ✓ | ✓ | — | 4 / 5 |
| Członek M2O | ✓ | ✓ | ✓ | ✓ | — | — | — | 4 / 4 |
| Projekt P | ✓ | — | ✓ | — | — | — | — | 2 / 2 |
| Współpracownik z grantem R2 | ✓ | — | — | ✓ | — | — | — | 2 / 2 |
| Po cofnięciu grantu i członkostwa | ✓ | — | — | — | — | — | — | 1 / 1 |

[Walidator](benchmarks/validate.py) sprawdza każdą rolę na stronach po jednym zbiorze, przy odczycie metadanych i aliasów, liczeniu, Open, pobieraniu bezpośrednim i zbiorczym oraz tworzeniu serii i eksportu. Dodatkowe próby obejmują ukryty alias tego samego źródła, niedozwolony zbiór, odwołanie do innego teleskopu, niezgodną wersję lub SHA, wycofanie i dokładną granicę embarga. Duplikat flagi nie podwaja H2. Zespół B pobiera jej oryginał. H2 nie zwiększa liczby punktów do otwarcia.

Gość eksportuje jeden wiersz z Paper i DOI, bez obowiązku współautorstwa. Członek M2O otrzymuje cztery wiersze z kompletem dozwolonych danych każdego wkładu. H1 i J1 wskazują zespół B, R2 wskazuje A. Obowiązek współautorstwa dotyczy całej pracy, gdy choć jeden wiersz tego wymaga. Zestawić wszystkie kontakty i cytowania. Kolejna praca dla tej samej wersji rozszerza listę cytowań w jednym wierszu. Utrata M2O pozostawia R1, a osobny grant pozwala dodatkowo odczytać R2 do jego cofnięcia. Po odtworzeniu tylko `archive.db` cofnięcia nadal obowiązują.

## Egzekwowanie na każdej drodze

- Nie zakładać wspólnej transakcji WAL w dwóch bazach. Wczytać wersję polityki i ograniczenia, przypiąć G i sprawdzić ponownie wersję polityki oraz terminy po obliczeniu odpowiedzi. Zmiana unieważnia wynik. Końcową decyzję i rozpoczęcie wydawania odpowiedzi koordynować z cofnięciami pod wspólną krótką blokadą. W przypadku utraty połączenia lub błędu sprawdzenia odmówić wydania.
- Wspólny serwis doboru ustala wersje indeksu i polityki, ważność sesji, dozwolone produkty i zakres grantu. Ograniczyć zapytanie **przed** agregacją, wyszukiwaniem aliasów, metadanymi, datami, licznikami, flagami, listą plików i stronicowaniem. Bez ujawniania niewidocznych źródeł przez pusty wiersz, błąd lub sugestię duplikatu. Wewnętrzna kontrola integralności importu nadal bada cały indeks.
- Bezpośrednie URL, API, RT4B, podgląd, krzywa, GLS, pobranie FITS, ZIP i eksport ponownie sprawdzają każdy produkt. Utrata choć jednego prawa w gotowej rewizji zatrzymuje jej wydanie. Użytkownik może jawnie otworzyć nowy podzbiór. Nie zmieniamy składu wykonywanej analizy w tle. Dopiero po autoryzacji serwer rozwiązuje ID i SHA do zweryfikowanego pliku. W ZIP lista flag zawiera wyłącznie wybrane dozwolone nazwy. Kolizje nazw rozstrzygać w obrębie tej listy. Wykluczenie archiwalne nie odbiera prawa odczytu. Do przywracania flag w sesji zachować osobno dozwolony pełny skład.
- Wyniki prywatne oznaczać `private, no-store` dla HTTP. Klucz wewnętrzny obejmuje generację, odbiorcę, rewizję, członkostwo, wersję polityki i parametry. Ważność najwyżej do najbliższego terminu decyzji. Przy cofnięciu unieważnić cache, oczekujące linki i wyniki, przerwać kolejne porcje transmisji. Sprawdzić decyzję przed wysłaniem pierwszych bajtów i przed kolejnymi porcjami. Nie można odzyskać już przekazanych bajtów.
- Dołączyć do eksportu i notebooka przypisania publikacji, źródła, kontakty, wymóg współautorstwa dla każdego wkładu oraz wynik łączny. Zachować uporządkowany zapis operacji ręcznych i API, stan sukcesu, parametry, domyślne wartości, wersje, SHA i flagi. Dwa przebiegi z HartRAO i bez niego zachowują własne wejścia. Odtworzenie w czystym środowisku bez LLM przechodzi kontrolę praw i wersji, brak danych przerywa wykonanie. Bez sekretów, prywatnych ścieżek, swobodnego SQL i cichego dobierania nowych epok.
- Zmiany polityki zatwierdzać transakcyjnie z numerem rewizji i potwierdzalnym identyfikatorem zdarzenia. Wysyłkę do audit.db uzgadniać idempotentnie według tego ID. Przy braku wiarygodnego stanu po odzyskaniu zablokować dostęp zależny od polityki. [Granice odzyskiwania](transactions-and-recovery.md).
