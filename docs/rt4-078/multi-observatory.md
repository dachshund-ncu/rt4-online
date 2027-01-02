# Jeden pomiar, wiele wersji i wspólna krzywa

Cel [#146](https://github.com/dachshund-ncu/rt4-docs/issues/146) i [#25](https://github.com/dachshund-ncu/rt4-docs/issues/25). Przykłady są syntetyczne. Nie stwierdzają dostępności danych partnerów ani zgodności ich kalibracji. [Schemat](schema.md) i [widoczność](access-policy.md) opisują wspólną podstawę.

## Trzy tożsamości

| Co identyfikujemy | Klucz i zachowanie |
|---|---|
| Fizyczna kopia | Namespace archiwum i dokładna ścieżka względna. Stat wykrywa zmianę, SHA-256 sprawdza bajty. Kopia na nowym dysku zmienia inode. Przeniesienie bez udokumentowanego mapowania wymaga oceny. |
| Pomiar | `obs_id` jest stałym kluczem wyprowadzonym z wersjonowanej, jednoznacznej reprezentacji pary (`telescope_id`, `provider_key`). Klucz dostawcy zawiera jego namespace i trwały numer pomiaru, w razie potrzeby także skan lub tor. ID teleskopu nadane raz, niezależne od etykiety i lokalizacji. |
| Produkt | `product_id` wiąże pomiar, klucz wersji dostawcy i skrót oryginału. Różne redukcje jednego pomiaru mogą mieć inne siatki, kalibracje i wersje. `supersedes` wskazuje zatwierdzonego poprzednika w tej samej obserwacji. Odzyskanie tych samych bajtów nie cofa licznika generacji ani historii operacji. |

**Propozycja dla historycznego RT4.** Ustalić trwały identyfikator kolekcji niezależny od bezwzględnego root. W braku źródłowego numeru użyć klucza zastępczego z namespace, pierwotnej ścieżki i SHA pierwszego potwierdzonego oryginału. Pierwszą wersję i ciągłość ustalać z bieżącego pliku oraz zweryfikowanego łańcucha `.versions`. Każda nowa wersja dziedziczy pomiar wyłącznie przez zatwierdzoną relację. Podmiana poza protokołem, nieciągła historia, zmiana nazwy lub brak dowodu oznaczają nowego kandydata bez odziedziczonych praw. Nie scalać na podstawie samego czasu. Identyczne bajty pod inną ścieżką zgłosić do rozstrzygnięcia.

Źródłem stałych kluczy partnerów i korekt tożsamości będzie zatwierdzony manifest pochodzenia danych obok wersji poza discovery, w kopii naukowej. Zapisywać mapowanie, dowód dostawcy, źródło kalibracji i wersję schematu manifestu. Dla RT4 bez wyjątków odzyskujemy ID z reguły i istniejących dowodów. Pierwszy wybór wymaga zatwierdzenia zamkniętego wykazu wersji i ich kopii. Manifest nie prowadzi drugiego dziennika operacji. Brak trwałego dowodu przy odbudowie blokuje przypisanie uprawnień. Dla starych obserwacji wpisać RT4 tylko przy potwierdzonym pochodzeniu archiwum. Można pozostawić NULL konfiguracji, zespołu, projektu, fizycznego źródła lub kalibracji. Bez pewnego teleskopu zachować plik w ocenie albo nadać odrębną, jawną przestrzeń nierozpoznanych pomiarów. Żadna nieznana wartość nie uzasadnia wspólnej analizy.

Obserwatorium opisuje miejsce, teleskop instrument, a `receiver` jego konfigurację w danym okresie. Pasmo katalogowe nie ustala rzeczywistego odbiornika. Projekt zleca obserwacje, odpowiedzialny zespół określa zasady użycia. `source` wymaga dowodu powiązania fizycznego. Katalog, alias, FITS OBJECT i współrzędne punktowania są oddzielnymi przesłankami. Docelowy wybór Cep A musi korzystać z zatwierdzonych asocjacji.

## Kolejne dostawy

1. Zweryfikować manifest, dostawcę, instrument, wersję i oryginalne bajty poza aktywnym drzewem. Odnaleźć wszystkie dopasowania włącznie z review i flagami. Dla RT4 zachować dzisiejszą ścisłą kontrolę importu i jawny wybór celu.
2. Ta sama para dostawcy i instrumentu, ten sam klucz wersji i SHA oznaczają idempotentne ponowienie. Bez nowej generacji, flag lub grantów. Inny skrót przy tym samym kluczu wersji to konflikt. Identyczne widmo lub MJD są sygnałem do przeglądu. Dwa instrumenty na tej samej linii i epoce to odrębne pomiary.
3. Dla poprawki wybrać dotychczasowy pomiar, potwierdzić nową wersję i zachować poprzednią. Dwie równoległe redukcje nie mogą podwoić punktu. Zatwierdzenia publiczne i wewnętrzne wydawać niezależnie. Konflikt w jednym katalogu wstrzymuje jego wybór. Nie przenosić automatycznie publikacji ani jawnych grantów. Nowa epoka dostaje własny status.
4. Najpierw porównać bieżące ID `rt4-v1-…`, skład i kolejność z ZIP. Zbiór naukowy z kilku instrumentów będzie jawną listą pomiarów i produktów z wielu namespace. Nie zmieniamy historycznego klucza RT4 ani zasady wspólnego katalogu dla zwykłego Open.

## Wybór bieżący i przypięty

W obrębie jednej generacji obowiązują [dwa katalogi](access-policy.md). Dla każdego pomiaru wybieramy najwyżej jeden produkt zgodnie z żądaniem i prawami. W połączonej serii różne punkty mogą pochodzić z różnych katalogów. Wskazanie kopii pochodzi z zatwierdzonego wykazu, wraz z zakresem flag. Niezależne pliki mogą mieć różne flagi. Każdy odczyt używa nazwy i zakresu właściwego pliku. Zatwierdzona kolejność wyboru preferuje uprawnioną wersję wewnętrzną, następnie publiczną. Członek M2O korzysta z umowy również dla nowych objętych nią epok. Po utracie wskazanej kopii można przypisać inną wyłącznie po ponownej kontroli produktu, SHA, zakresu i flag.

W publikacji lub zamkniętej rewizji przypinamy uporządkowaną listę ID obserwacji, instrumentów, produktów i wersji, sumy oraz stan flag i parametry analizy. Jawne porównanie redukcji może wskazać dwa produkty jednego pomiaru. Nie liczymy ich jako dwóch niezależnych epok. Zachowujemy [pochodzenie redukcji](reduction-provenance.md) i oddzielnie weryfikujemy aktualne prawo do każdego wkładu.

| Próba na R1 u właściciela | Wiersze dozwolonych ścieżek przed poprawką | Domyślne punkty po poprawce |
|---|---:|---:|
| Dwie dostępne wersje | 2 | 1 |
| Dwie kopie jednej wersji | 2 | 1 |
| Dwie kopie v1 i jedna v2 | 3 | 1 |

[Pomiar](results/queries.json) odtwarza poprzednie złączenie na tych samych sztucznych danych. W nowej wersji nawet dwie tabele i dwa RAW na redukcję nie zwiększają liczby punktów. Bez zatwierdzenia w obu katalogach otrzymujemy zero domyślnych punktów R1. Identyczny ponowny import pozostawia wcześniejszy wybór. Po podmianie właściciel wybiera wewnętrzną R1-v2 z tabelą B. Gość nadal otrzymuje R1-v1 z A w zwykłej serii. Po promocji v2 Paper nadal wskazuje v1. Rollback odtwarza wybór v1 w nowej generacji, z aktualną polityką.

## Przeliczenia i pochodzenie punktu

Dla każdej wielkości rozdzielić zapis źródłowy, interpretację fizyczną (deklaracja dostawcy lub dokumentacja) i wynik przeliczenia. Zapis obliczeń ma wskazywać regułę, parametry, oprogramowanie, stan korekcji i niepewność. Nie przyjmować domyślnie konwencji RT4 dla partnerów.

| Wielkość | Co zachować i co wstrzymuje łączenie |
|---|---|
| Czas | Tekst, format JD/MJD/ISO/rok dziesiętny i definicja ułamka roku, skala UTC/TAI/TT, początek/środek/koniec integracji, czas trwania, dokładność. MJD UTC do sortowania po potwierdzonym przeliczeniu. Bez narzucania kroku 15 min i fikcyjnej precyzji. Nieznana skala wyłącza porównanie czasów. |
| Linia i oś | Zapisać REST deklarowaną, używaną w redukcji i ewentualną referencyjną z cytowaniem oraz niepewnością. Definicja prędkości, układ, kolejność kanałów, rozdzielczość, korekcje i dowody strojenia mają pozostać odtwarzalne z produktu i manifestu. Nie nakładać poprawek ponownie. REST ani MOLECULE nie dowodzą rzeczywistego strojenia X/M. |
| Polaryzacja i amplituda | Mapowanie LHC/RHC, skrętność, znak V, normalizacja I/V, oryginalna jednostka, kalibracja, współczynniki i wersje. Nie mieszać K i Jy bez reguły. Oddzielić RMS z okien i estymatora od niepewności skali. Brak podstaw do unifikacji dopuszcza prezentację oddzielnych serii. |
| Punkt | ID obserwacji, instrument, konfiguracja, projekt, produkt z SHA, wersja redukcji i kalibracji, oryginalny i użyty czas, maski i flagi, miara, polaryzacja, granice i faktyczne próbki na natywnej osi, jednostka, niepewność, przyczyna luki. Dołączyć odnośnik do operacji SALSY i warunków użycia. |

SQL wybiera wejścia. Wartość punktu wylicza SALSA po walidacji. Kanał wspólny wymaga zgodności siatek. Dla natywnych osi zachować miejscowy dobór i braki pokrycia. Resampling wymaga jawnego wyboru metody i parametrów. Przy odbiorze partnera porównać parę kontrolną, centroid, całkę, znak V, obsługę różnego REST i niepełnego czasu, tolerancje odnieść do rozdzielczości.

## Zapytania demonstracyjne

W [queries.sql](queries.sql) ustawiono `source=cep`, `line=CH3OH 6668`, `telescope=iMet`. Poniżej działające przykłady dla syntetycznego członka M2O. Wykonanie i surowy wynik zawierają [walidator](benchmarks/validate.py) i [JSON](results/queries.json).

| Zapytanie | Rezultat |
|---|---|
| `by_source` | Wszystkie dostępne Cep A w kolejności H1, J1, R1, R2 |
| `without_hartrao` | J1, R1, R2 |
| `telescope` | J1 |
| `common_line` | HartRAO 1, RT4 2, iMet 1 |
| `simultaneous` | H1–J1, H1–R1, R1–J1. Tu dokładnie równe syntetyczne MJD UTC oznaczają ten sam środek. W danych partnerów wymagać zgodnych definicji, tolerancji lub przecięcia przedziałów |
| `series` | Cztery uporządkowane wejścia z czasem, wersją produktu i stanem kalibracji. W próbie R2 jest w K, R1 w Jy. Bez przeliczenia prezentować osobno |
| `export` | Te same ID, dodatkowo wersje oprogramowania, kontakt, cytowania i zasady użycia. SQL nie wylicza amplitud |

Teraz potrzebne są stabilne klucze, możliwość zachowania braków i pochodzenia, natywne konwencje oraz zgodność RT4. Dostawy partnerów, publiczne łączenie instrumentów, przeliczenia i notebooki wymagają odrębnych uzgodnień i testów.
