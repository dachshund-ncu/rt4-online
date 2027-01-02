# RT4-078 · Faza A · Indeks archiwum

**Do przeglądu PI.** [#79](https://github.com/dachshund-ncu/rt4-docs/issues/79) i [#146](https://github.com/dachshund-ncu/rt4-docs/issues/146). Proponuję przejść po akceptacji do porównania SQLite z ZIP na kopii. Produkcja pozostaje przy `rt4-live-index-v2`. Ten PR zawiera dokumentację, prototyp SQL i narzędzia pomiarowe poza aplikacją. Nie przełącza indeksu, nie wdraża kont ani importu partnerów.

## Najważniejsze wyniki

Na drugiej kopii 74 255 FITS i 426 zbiorów budowa zajęła 211,41 s. Dodanie jednego FITS przez skan kosztowało 15,12 s, w tym 7,42 s audytu MOLECULE i 2,35 s przygotowania ZIP. Niezmieniony refresh trwał 5,45 s bez publikacji. Pierwszy odczyt nowej generacji zatrzymał czytelnika na 1,36 s. Wybór G107 zajmował ok. 8 ms z 5,83 s otwierania. Szczegóły obu przebiegów, pamięć i zapisane bajty są w [raporcie](baseline-performance.md).

Warto sprawdzić, ile zyskamy na odczycie samych potrzebnych wierszy i przyrostowym zapisie. Utrzymać dotychczasową walidację, oryginały, historię oraz rozdział odczytu, zapisu i warunków naukowego użycia. **Nie ma jeszcze porównania wydajności z działającym backendem SQLite.**

| Pytanie do przeglądu | Materiał |
|---|---|
| Co zatwierdza PI i w jakiej kolejności? | [Decyzje](decisions-for-pi.md) · [Kroki B1–B8](implementation-plan.md) |
| Które ścieżki zależą od ZIP? | [Audyt kodu](current-architecture.md) · [Dwa diagramy przepływu](data-flow.md) |
| Co mierzymy na kopii? | [Metoda i wyniki](baseline-performance.md) · [Skrypt pomiarowy](benchmarks/zip_baseline.py) · [Wyniki ZIP](results/zip.jsonl) |
| Jak odpytać indeks? | [ERD i uzasadnienie](schema.md) · [DDL](schema.sql) · [SQL](queries.sql) · [Wiersze i EXPLAIN](results/queries.json) |
| Jak rozróżnić równoczesne obserwacje i wersje? | [RT4, iMet i HartRAO](multi-observatory.md) · [Polityka, publikacje i macierz](access-policy.md) |
| Co przy przerwaniu operacji? | [Blokady, commit, macierz awarii i kopie](transactions-and-recovery.md) · [Aktywacja i powrót](migration-and-rollback.md) |

## Granice weryfikacji

Przeprowadzono dwa przebiegi ZIP na niezależnych kopiach lokalnych oraz próby z publicznymi plikami z `sample_data/`. Do wyników z archiwum trafiły tylko statystyki. Prototyp SQLite działa na siedmiu sztucznych epokach trzech instrumentów w pamięci. Skrypt `python docs/rt4-078/benchmarks/validate.py` odtwarza zapytania, macierz i plany bez zależności zewnętrznych. Osobno wykonano DDL na pustym pliku i sprawdzono po ponownym otwarciu integralność oraz klucze obce. [Instrukcja odtworzenia](baseline-performance.md#odtworzenie).

Zestaw poniżej przeszedł na Pythonie 3.13 w środowisku uv.lock. **612 testów** obejmuje dotychczasowy kod. `pip check` nie wykazał niespełnionych zależności. Nie jest to pełny odbiór aplikacji. Nie przeprowadzano migracji, prób awarii przyszłego backendu, rzeczywistego restore Restic, uruchomienia partnerów ani wdrożenia na Dachstudzie.

```bash
uv run --offline --locked python -m pytest -q tests/test_archive*.py \
  tests/test_molecule.py tests/test_transitions.py tests/test_mixed_rest.py tests/test_pilot.py
pip --no-cache-dir --python .venv check
```

## Materiały źródłowe

- [Odbiór RT4-110](https://github.com/dachshund-ncu/rt4-docs/tree/b0f426a06fb6e37d5b2b05642b3d7353b3f5496e/docs/rt4-110) wyznacza próby porównawcze dotyczące selekcji, pobierania, SSDDR, pochodzenia produktów i nauki. [#1](https://github.com/dachshund-ncu/rt4-docs/issues/1) dotyczy zgodności inwentarzy, [#44](https://github.com/dachshund-ncu/rt4-docs/issues/44) etykiet i strojenia.
- [#25](https://github.com/dachshund-ncu/rt4-docs/issues/25) określa zakres wymiany, [#65](https://github.com/dachshund-ncu/rt4-docs/issues/65) role, [#147](https://github.com/dachshund-ncu/rt4-docs/issues/147) wymagania odtwarzalnych analiz.
- [#41](https://github.com/dachshund-ncu/rt4-docs/issues/41), [#98](https://github.com/dachshund-ncu/rt4-docs/issues/98), [#120](https://github.com/dachshund-ncu/rt4-docs/issues/120) i [#121](https://github.com/dachshund-ncu/rt4-docs/issues/121) określają granice utrzymania, kopii, audytu i rollbacku.
