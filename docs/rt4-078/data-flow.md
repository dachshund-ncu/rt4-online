# Przepływ danych i granice publikacji

## Dzisiaj

```mermaid
flowchart TD
    CLI["start_archive.sh / pilot / scheduler"] --> Refresh["archive_live.refresh_locked"]
    Direct["rt4-archive-refresh"] --> Refresh
    Tree["FITS i flagged_obs.dat"] --> Scan["walk, stat i skan list"]
    Zip["index.zip v2"] -->|cache.json| Scan
    Refresh --> Scan
    Scan -->|zmiana lub brak dowodu| Decode["archive_pilot i SALSA"]
    Scan -->|ponowne użycie| Evidence["dowody i karty"]
    Decode --> Evidence
    YAML["transitions.yaml"] --> Rules["Registry.classify"]
    Evidence --> Rules
    Rules --> Groups["OBJECT i linia, lokalizacje, listy, review"]
    Groups -->|zmiana| Build["cały ZIP w katalogu prywatnym"]
    Build --> Verify["verify_inputs i kontrola bazy"]
    Verify -->|replace i fsync| Zip
    Groups -->|snapshot pilota| Audit["MOLECULE po sukcesie refresh"]
    Audit --> Report["manifest, CSV i wskaźnik"]
    Report --> Normalize["normalize-molecule / history"]
    Zip --> Live["LiveArchive.snapshot i kontrola pending"]
    Live --> Read["ArchiveIndex.read"]
    Pinned["PinnedIndex z zatwierdzeniami"] --> Read
    Read --> View["ArchiveSnapshot i Generation"]
    View -->|catalogue| Page["podsumowania, grupy i filtry"]
    Page -->|wybrane ID i znacznik| Pick["select na migawce żądania"]
    View --> Pick
    Pick --> Counts["liczniki flag"]
    Pick --> Viewer["Open, sesja, RT4B i eksport naukowy"]
    Pick --> Download["Download FITS lub ZIP z flagami"]
    Tree --> Viewer
    Tree --> Download
    Viewer -->|jawne Apply| Flags["archive_write.stage_index"]
    Zip --> Flags
    Flags -->|lista i nowy ZIP| Zip
    SSDDR["SSDDR lub upload FITS"] --> Review["staging i przegląd"]
    Zip -->|ten sam fingerprint| Physical["ZipEvidence i WriteEvidence"]
    Physical --> Inventory["Inventory z odrzuceniami"]
    Live -->|dozwolone cele| Inventory
    Inventory --> Review
    Past["index.zip.history"] --> Review
    Review --> Add["import przez linki"]
    Review --> Swap["wersjonowana podmiana"]
    Normalize --> Swap
    Add --> Tree
    Swap --> Tree
    Swap --> Versions["index.zip.versions"]
    Add --> Refresh
    Swap --> Refresh
    Tree --> Backup["maintenance_backup i Restic"]
    Versions --> Backup
    Past --> Backup
    Zip --> Backup
    Init["index init w nowym stanie"] --> DB["db/archive.db v2"]
    Tree --> Full["index build, pełny skan bez cache"]
    Full --> Candidate["Wiersze tymczasowe, kontrola wejść i generacji"]
    Full --> Summaries["B4.5 · build_summaries dla opublikowanych ID, bez kolejnego skanu"]
    Summaries --> Candidate
    External["rsync, scp, zmiany poza usługą"] --> Tree
    Tree --> Delta["B5.5 · jawny index refresh, pełny wykaz"]
    DB -->|sprawdzone dowody, skład i listy| Delta
    Versions --> Delta
    Delta --> Base["Kontrola obrazu albo pełna weryfikacja podstawy"]
    Base -->|bez zmian| Same["Powtórne kontrole wejść, odczyt z zachowaniem tokenu"]
    Base -->|wykaz, OBJECT, SHA, polityka, historia| Qualify["Klasyfikacja w zakresie zależności, flagi i MOLECULE"]
    Base -->|niespójność| Stop["Odmowa publikacji"]
    Qualify --> Affected["Poprzedni i obecny skład, zależności list, build_summaries dla zmienionych ID"]
    Affected --> Diff["Różnica po kluczach, kontrola wejść i podstawy"]
    Diff -->|tylko zmienione wiersze i token w jednej transakcji| DB
    Candidate -->|wspólny commit składu, podsumowań i generacji| DB
    DB --> Catalogue["dataset i dataset_summary, dozwolone ID, kontrola skrótu"]
    Catalogue --> CompareReads
    DB --> Check["index compare, zgodność z ZIP i B1"]
    Zip --> Check
    DB -->|tylko na żądanie operatora| Select["B4 · SQLiteIndex, wybór ID i dowodów"]
    Select --> CompareReads["index compare-reads · lokalne klienty testowe Flask"]
    Check -->|zgodność B3 na obrazie| CompareReads
    Live --> CompareReads
    CompareReads --> ReportB4["raport operatora, bez połączenia z WWW"]
    DB --> Diagnose["index status, verify i backup-test"]
    DB -->|jeśli istnieje| Image["Connection.backup i kontrola obrazu"]
    Image --> Backup
    Backup --> Test["izolowane restore-test i nowy ZIP"]
    Test -->|obraz B2| VerifyDB["schemat, generacja, integralność i klucze obce"]
```

Strzałki pokazują zależności, szczegóły blokad i kolejność zatwierdzania podaje [audyt](current-architecture.md). Dwa typy pending osłaniają operacje na drzewie. Raport MOLECULE jest osobnym wynikiem pilota. ZIP pobrany przez użytkownika nie bierze udziału w publikacji indeksu.

## Po akceptacji projektu

```mermaid
flowchart LR
    Disk["FITS, listy, wersje, manifesty pochodzenia"] --> Prepare["skan i wspólna walidacja"]
    Proof["Decyzje o wyborze, manifesty redukcji i skróty RAW oraz tabel"] --> Prepare
    Rules["YAML, polityki i SALSA"] --> Prepare
    Prepare --> Delta["prywatny wynik względem G"]
    Delta --> Writer["blokada, kontrola wejść i G, zapis różnicy"]
    Mutate["zatwierdzona operacja"] --> Journal["istniejący pending + tx"]
    Journal --> Disk
    Journal --> Writer
    Writer -->|jeden COMMIT| DB[("archive.db z G'")]
    DB -->|tx i generacja| Recovery["rozliczenie pending"]
    DB --> Read["krótki snapshot G'"]
    Users[("users.db w przyszłości")] -->|dostęp publiczny, M2O i wyjątki| Read
    Read --> Access["dostępne produkty z aktualną zgodą"]
    Access --> Select["wybór osobno dla każdego pomiaru"]
    Public["decyzja publiczna i prawo publiczne"] --> Select
    Internal["decyzja wewnętrzna i grant badacza"] --> Select
    Select --> Live["jedna zweryfikowana kopia"]
    Live -->|aktywna| Sidecar["członkostwo i nazwa pliku"]
    Live -->|historyczna| Receipt["pierwotny zbiór, czas i nazwa"]
    Sidecar --> Match["nazwa w bieżącej liście zbioru"]
    Receipt --> Match
    Match --> Visible["dopuszczone pozycje"]
    Visible --> Meta["wyszukiwanie, grupy i liczniki"]
    Visible -->|z flagami| Set["lista produktów i skróty"]
    Visible -->|bez wykluczonych| Science["Open, seria i eksport"]
    Science --> Set
    Access -->|dokładna wersja i SHA| Exact["odczyt historyczny"]
    Exact --> Set
    Access --> Extra["osobna zgoda i kontrola wejść redukcji"]
    Users --> Extra
    Disk --> Check["kontrola oryginałów, historii i list"]
    Set --> Check
    Check --> Result["rewizja lub gotowe pobranie"]
    Users -->|ponowna kontrola| Result
    Recovery --> Log[("audit.db w przyszłości")]
```

Produkt z historii może pozostać domyślną pozycją katalogu. Tylko jawne żądanie dokładnej wersji omija [wybór katalogowy](access-policy.md), zachowując kontrolę praw i sumy. [Dowody redukcji](reduction-provenance.md) są potrzebne do jej powtórzenia. Ich brak nie odbiera dostępu do zachowanego FITS.

Podczas porównania tylko aktywny backend potwierdza zapis. Drugi czyta ten sam ustabilizowany stan. Błąd porównania zatrzymuje przełączenie. Granicą publikacji jest [transakcja aktywnego indeksu](transactions-and-recovery.md).
