# Dostęp do obserwacji i warunki użycia

Projekt dla [#146](https://github.com/dachshund-ncu/rt4-docs/issues/146), [#65](https://github.com/dachshund-ncu/rt4-docs/issues/65) i [#147](https://github.com/dachshund-ncu/rt4-docs/issues/147). [Zapytania testowe](benchmarks/policy-fixture.sql) działają wyłącznie w pamięci na danych wymyślonych. W aplikacji nie dodano kont ani mechanizmu autoryzacji.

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
    RESPONSIBLE ||--o{ BINDING : "zgoda zespołu"
    BINDING ||--o{ PERMISSION : "konkretny produkt"
    BINDING ||--o{ PUBLISHED_PRODUCT : "epoka i zakres"
    PUBLICATION ||--o{ PUBLISHED_PRODUCT : "DOI lub ID pracy"
    BINDING {
        text product_id PK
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

`binding` chroni czwórkę obserwacja, teleskop, wersja produktu, SHA. Sprawdzać wszystkie składniki przy odczycie, bez FK między bazami. Publikacja wiąże ten klucz z ID pracy, DOI jeśli nadano, zakresem, akceptacją i ewentualnym odniesieniem do opisanego przedziału. Nie rozszerzać widoczności na podstawie źródła, daty, równego MJD, linii ani innego teleskopu. Nowy pomiar, poprawka albo rollback do starszego produktu bez bieżącej zgody nie dziedziczy praw.

**Do uzgodnienia z zespołem** pozostaje propozycja PI, aby dla każdej objętej publikacją epoki publiczne było całe widmo, również kanały poza analizowanym zakresem. Symulacja zakłada zatwierdzone `full` wyłącznie dla R1. Przy samym `interval` brak automatycznego udostępnienia pełnego FITS. Węższa polityka wymagałaby osobnej kontrolowanej reprezentacji opublikowanego fragmentu przed uruchomieniem. Nie zakładać możliwości bezpiecznego ograniczenia dostępu samym kadrowaniem wykresu.

**Ochrona przed poszerzeniem dostępu po rollbacku.** Przed przełączeniem porównać zakresy uprawnień do poszczególnych wersji według dzisiejszych reguł. Starszy produkt z dawnym publicznym oznaczeniem nie może automatycznie zastąpić wersji o węższym zakresie. Zablokować przełączenie przy nieudowodnionej ciągłości lub nowym zakresie odbiorców do osobnego rozstrzygnięcia przez właściciela. Nie przenosić starych grantów ze snapshotu. Przykładowo po cofnięciu grantu R2 i odtworzeniu dawnego drzewa współpracownik nadal widzi tylko R1. Jeśli stary produkt nie ma powiązania, pozostaje niewidoczny również dla gościa.

Wcześniejsze publicznie udostępnione wersje zinwentaryzować i zatwierdzić jawnie jako baseline. Porównać listę i liczniki gościa przed uruchomieniem polityk. Nie oznaczać całego przyszłego katalogu jako publicznego. Do wdrożenia egzekwowania praw przyjmować wyłącznie materiał dopuszczony do obecnego profilu pilota. Nowe prywatne dostawy pozostają poza discovery. Nie otwierać starej usługi ZIP na takim materiale bez równoważnych zabezpieczeń.

## Próba widoczności

Dwa fikcyjne zespoły obserwują Cep A w CH3OH 6668. A odpowiada za R1 i R2 w RT4, B za J1/J2 w iMet i H1/H2 w HartRAO. R1 jest opublikowana. R1, H1 i J1 mają to samo MJD. Umowa M2O obejmuje H1, J1 i późniejszą R2. H1 jest dostępna też projektowi P. H2 jest prywatna i oflagowana. J2 ma zatwierdzoną datę publicznego odczytu od 2028-01-01 UTC. R3 to nowa epoka bez polityki.

| Stan na 2027-01-02 UTC | R1 | J1 | H1 | R2 | H2 | J2 | R3 | Open / pobranie |
|---|---|---|---|---|---|---|---|---|
| Gość lub konto bez grantów | ✓ | — | — | — | — | — | — | 1 / 1 |
| Członek A | ✓ | — | — | ✓ | — | — | — | 2 / 2 |
| Członek B | ✓ | ✓ | ✓ | — | ✓ | ✓ | — | 4 / 5 |
| Członek M2O | ✓ | ✓ | ✓ | ✓ | — | — | — | 4 / 4 |
| Projekt P | ✓ | — | ✓ | — | — | — | — | 2 / 2 |
| Współpracownik z grantem R2 | ✓ | — | — | ✓ | — | — | — | 2 / 2 |
| Po cofnięciu grantu i członkostwa | ✓ | — | — | — | — | — | — | 1 / 1 |

[Walidator](benchmarks/validate.py) wykonuje [zapytania](queries.sql) z kontekstem każdego aktora. `visible` to widok TEMP nad syntetycznym załącznikiem `policy`, używany tylko do demonstracji. Jedna wersja czasu UTC, pojedynczy projekt i umowa, stan aktywny lub cofnięty oraz jawne daty uwolnienia upraszczają próbę. Nie ma połączenia z kontami. Kontekst ma pochodzić wyłącznie z serwera. Przykład kontroli tej samej serii po zmianie uprawnień wygląda następująco.

```sql
UPDATE context SET actor = 'member';
SELECT obs_id, telescope_id, needs_coauthorship FROM visible
WHERE source_id='cep' ORDER BY mjd_utc, obs_id;
UPDATE policy.membership SET revoked=1 WHERE actor='member';
SELECT obs_id FROM visible WHERE source_id='cep' ORDER BY obs_id;
```

Pierwszy wynik obejmuje H1, J1, R1 i R2, drugi wyłącznie R1. Osobny grant R2 działa także po utracie M2O. Test sprawdza jego cofnięcie, ponowienie importu, niezgodny teleskop, zmianę produktu, powrót do oryginału i dokładną granicę embarga. `export` dla gościa zwraca (1, 0), dla M2O (4, 1). Druga liczba oznacza obowiązek współautorstwa. W eksporcie grupować wszystkie wymagane kontakty i publikacje, nie tylko wartość logiczną.

## Egzekwowanie na każdej drodze

- Nie zakładać wspólnej transakcji WAL w dwóch bazach. Wczytać wersję polityki i ograniczenia, przypiąć G i sprawdzić ponownie wersję polityki oraz terminy po obliczeniu odpowiedzi. Zmiana unieważnia wynik. Końcową decyzję i rozpoczęcie wydawania odpowiedzi koordynować z cofnięciami pod wspólną krótką blokadą. W przypadku utraty połączenia lub błędu sprawdzenia odmówić wydania.
- Wspólny serwis doboru ustala wersje indeksu i polityki, ważność sesji, dozwolone produkty i zakres grantu. Ograniczyć zapytanie **przed** agregacją, wyszukiwaniem aliasów, metadanymi, datami, licznikami, flagami, listą plików i stronicowaniem. Bez ujawniania niewidocznych źródeł przez pusty wiersz, błąd lub sugestię duplikatu. Wewnętrzna kontrola integralności importu nadal bada cały indeks.
- Bezpośrednie URL, API, RT4B, podgląd, krzywa, GLS, pobranie FITS, ZIP i eksport ponownie sprawdzają każdy produkt. Utrata choć jednego prawa w gotowej rewizji zatrzymuje jej wydanie. Użytkownik może jawnie otworzyć nowy podzbiór. Nie zmieniamy składu wykonywanej analizy w tle. W ZIP lista flag zawiera wyłącznie wybrane dozwolone nazwy.
- Wyniki prywatne oznaczać `private, no-store` dla HTTP. Klucz wewnętrzny obejmuje generację, odbiorcę, rewizję, członkostwo, wersję polityki i parametry. Ważność najwyżej do najbliższego terminu decyzji. Przy cofnięciu unieważnić cache, oczekujące linki i wyniki, przerwać kolejne porcje transmisji. Sprawdzić decyzję przed wysłaniem pierwszych bajtów i przed kolejnymi porcjami. Nie można odzyskać już przekazanych bajtów.
- Dołączyć do eksportu i notebooka przypisania publikacji, źródła, kontakty, wymóg współautorstwa dla każdego wkładu oraz wynik łączny. Zachować uporządkowany zapis operacji ręcznych i API, stan sukcesu, parametry, domyślne wartości, wersje, SHA i flagi. Dwa przebiegi z HartRAO i bez niego zachowują własne wejścia. Odtworzenie w czystym środowisku bez LLM przechodzi kontrolę praw i wersji, brak danych przerywa wykonanie. Bez sekretów, prywatnych ścieżek, swobodnego SQL i cichego dobierania nowych epok.
- Zmiany polityki zatwierdzać transakcyjnie z numerem rewizji i potwierdzalnym identyfikatorem zdarzenia. Wysyłkę do audit.db uzgadniać idempotentnie według tego ID. Przy braku wiarygodnego stanu po odzyskaniu zablokować dostęp zależny od polityki. [Granice odzyskiwania](transactions-and-recovery.md).
