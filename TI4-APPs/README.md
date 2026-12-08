# Twilight Imperium IV - wspólny draft 4 graczy

Niezależny prototyp multiplayer bazujący na poprzednim demonstratorze HTML. Nie jest forkiem TI4 Lab.

## Funkcje

- Jeden link do pokoju dla czterech graczy.
- Rezerwowanie miejsca przez wpisanie imienia i przycisk **Zarezerwuj**.
- Każde miejsce chronione osobnym 256-bitowym tokenem zapisanym w `localStorage` przeglądarki; zajętego miejsca nie można ponownie zarezerwować.
- Każdy gracz widzi tylko swoje **3 wylosowane rasy**, wybiera jedną; rasy nie powtarzają się między przydziałami.
- Organizator uruchamia budowanie galaktyki, gdy wszyscy wybrali rasy.
- Pełna mapa dla 4 osób: Mecatol Rex + 4 układy macierzyste + 32 heksy, bez korytarzy nadprzestrzennych.
- Każdy gracz otrzymuje 5 niebieskich i 3 czerwone rzeczywiste kafelki układów z podstawki i Proroctwa królów; może układać je tylko w swojej turze (kolejność węża).
- Synchronizacja widoku przez polling co około 2 sekundy, niezależnie od przeglądarki.
- Zapis do SQLite, eksport JSON, reset i zwolnienie miejsca przez organizatora.

**Katalog heksów:** 54 rzeczywiste kafelki do losowania (36 niebieskich, 18 czerwonych), zgodnie z numeracją podstawki 19-50 i Proroctwa królów 59-80. Widok oraz eksport JSON zawierają nazwy i liczbę planet, zasoby, wpływy, specjalizacje technologiczne (biotyka / cybernetyka / napędy / wojna), cechy (kulturowa / przemysłowa / niegościnna), legendarność, tunele czasoprzestrzenne i anomalie. Węzeł tuneli, kafelki korytarzy i układy macierzyste nie są losowane do galaktyki.

**Ograniczenia demonstratora:** Nie ma logowania kontem, historii cofania ruchów, niezależnej weryfikacji tożsamości poza tokenem rezerwacji miejsca. Kto pierwszy zajmie *wolne miejsce*, ten otrzymuje prawo do tego miejsca, ale nie zyskuje prawa do wyboru ras pozostałych graczy. Połączenie HTTP poza localhost nie jest szyfrowane.

## Szybki start - Docker

### 1. Sprawdzenie stanu

```bash
docker compose version
```

### 2. Uruchomienie

W katalogu z plikami projektu:

```bash
docker compose up -d --build
```

### 3. Weryfikacja

```bash
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

Otwórz na serwerze `http://127.0.0.1:8000/`. Wybierz „Utwórz nowy pokój”, następnie skopiuj link i prześlij go graczom.

Docker Compose wiąże port **wyłącznie do `127.0.0.1:8000`**. Aby udostępnić aplikację przez internet, skieruj do niej istniejący reverse proxy obsługujący HTTPS (np. Caddy/Nginx). Nie wystawiaj portu 8000 bezpośrednio bez TLS.

Przykład konfiguracji Caddy dla własnej domeny (podmień `draft.example.pl`):

```caddy
 draft.example.pl {
   reverse_proxy 127.0.0.1:8000
 }
```

Zabezpiecz dostęp do strony (np. dodatkowym uwierzytelnieniem reverse proxy), jeśli link ma być wykorzystywany poza zaufaną grupą.

## Lokalne uruchomienie bez Dockera

Wymaga Python 3.11+.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
export TI4_DB_PATH=./draft.sqlite
uvicorn app:app --host 127.0.0.1 --port 8000
```

## Zasada działania rezerwacji

1. Organizator tworzy pokój i otrzymuje w swojej przeglądarce sekretny token administracyjny.
2. Każdy gracz otwiera wspólny link, wpisuje imię i rezerwuje wolne miejsce.
3. API wykonuje rezerwację w transakcji SQLite `BEGIN IMMEDIATE`, dlatego dwie jednoczesne próby zajęcia tego samego miejsca nie powodują podwójnej rezerwacji.
4. Serwer odsyła sekret rezerwacji **tylko** przeglądarce, która pomyślnie zajęła miejsce. W bazie przechowywany jest jego hash SHA-256.
5. Wybór rasy i ruch heksu wymagają tego sekretu, a serwer sprawdza właściciela miejsca, etap i kolejkę.
6. Organizator może zwolnić błędnie zajęte miejsce przed rozpoczęciem mapy.

**Uwaga dotycząca `localStorage`:** po skasowaniu danych przeglądarki token właściciela miejsca lub organizatora zostanie utracony. Organizator może wówczas zwolnić miejsce. Token administratora powinien być przechowywany w bezpiecznym miejscu, jeśli aplikacja będzie używana długoterminowo.

## Pliki

- `app.py` - API FastAPI i trwały stan SQLite
- `static/index.html` / `static/site.css` / `static/app.js` - interfejs
- `Dockerfile` / `compose.yaml` - wdrożenie kontenerowe
- `requirements.txt` - biblioteki

## Dostępność i hosting

Uruchomienie testowe w kontenerze nie jest stałym hostingiem. Aby link działał dla znajomych, aplikacja musi być uruchomiona na serwerze mającym publiczny HTTPS albo w platformie hostującej kontenery z trwałym dyskiem SQLite.

## Render Free - wdrożenie demonstracyjne

Aplikacja może działać na darmowym Render Web Service z runtime Docker:

- Repozytorium: `https://github.com/sparxizna/boardgames`
- Branch: `main`
- Docker context: `TI4-APPs`
- Dockerfile path: `TI4-APPs/Dockerfile`
- Plan: **Free** (bez płatnych zasobów)
- Region: Frankfurt
- Health check: `/health`
- Port: `10000` (`PORT` dostarczane przez platformę lub wartość domyślna)
- Baza SQLite: `/data/ti4.sqlite` w nietrwałym systemie plików.

**Ograniczenia darmowego hostingu:** Nie ma trwałego dysku. Pokoje i wybory mogą zostać utracone po wdrożeniu nowej wersji, restarcie/ponownym uruchomieniu kontenera. Ten wariant służy wyłącznie do demonstracji, nie do przygotowania właściwej rozgrywki na konkretny termin. Eksportuj wynik po zakończeniu draftu, zanim zamkniesz stronę.

**Uwaga dotycząca zasad gry:** Prototyp zawiera katalog numerów i parametrów rzeczywistych kafelków 19-50 i 59-80. Katalog dotyczy stanu początkowego - nie uwzględnia modyfikatorów kart dołączanych podczas rozgrywki. Grafiki kart i planszy nie są kopiowane. Wartości należy zweryfikować z elementami fizycznej gry przed rozpoczęciem właściwej rozgrywki.

Aplikacja nie zawiera PDF-ów z instrukcjami i nie publikuje żadnych materiałów z repozytorium poza kodem w `TI4-APPs`.

## Katalog mapy (wersja od 2026-12-07)

- `data/tiles_catalog.tsv` - numer kafelka, kolor, planety, zasoby, wpływy, specjalizacje technologiczne, cechy, legendarność, tunele i anomalie.
- `GET /api/tiles` - pełny katalog kafelków, w tym zawartość obu wydań, możliwy do przeszukiwania programistycznie.
- W graficznym edytorze każdy heks pokazuje sumy Z/W; kliknięcie gotowego heksu wyświetla wszystkie planety i ich szczegółowe wartości.
- Źródła reguł: instrukcje PDF przechowywane w repozytorium `boardgames`. Dane liczbowe kafelków dodatkowo zestawiono z publicznym katalogiem `TI4 Lab` (`src/data/rawSystemData.ts`), z wykorzystaniem wyłącznie faktów o nazwach/liczbach, bez kopiowania kodu ani grafik. Nazwy legendarnych planet i zdolności dostosowano do polskiej instrukcji `TI10_Rulebook_v3_POL_3(2).pdf`.
## Walidacja budowy galaktyki - reguły z instrukcji

Źródło: `TI4_PoK_Living_Rules_Reference_v2.0_EN.pdf`, drukowana s. 5, **COMPLETE SETUP / PLACE SYSTEM TILES**.

- Wąż: kolejność od mówcy, po czwartym graczu odwrócenie.
- Wewnętrzny pierścień musi być kompletny przed kolejnym.
- Układy z **anomaliami** nie mogą sąsiadować ze sobą, jeśli istnieje alternatywny ruch. Czerwone puste heksy nie są anomaliami. Dotyczy także anomalii z planetami, np. Cormund i Everra.
- Układy z tunelem **alfa** (odpowiednio **beta**) nie mogą sąsiadować z innym układem z tym samym tunelem, gdy istnieje inny ruch. Różne rodzaje tuneli mogą sąsiadować.
- Wyjątek *unless there is no other option*: serwer sprawdza **wszystkie pozostałe heksy danego gracza i wszystkie wolne pola aktywnego pierścienia**. Jeśli żadna para nie spełnia obu ograniczeń, zezwala na ruch wymuszony.
- Nie można obejść walidacji przez zapytanie HTTP do API. UI pokazuje dozwolone pola wybranego heksu i informuje o wyjątkach.

Uwaga: wyjątek z angielskiej instrukcji nie definiuje szczegółowego algorytmu rozstrzygającego „brak innej możliwości”. Aplikacja przyjmuje powyższą ostrożną interpretację; ograniczenia nie są sprawdzane dla już położonych heksów w starszych pokojach.

## Weryfikacja heksów i grafiki

Każda karta heksu ma link do zewnętrznego [katalogu rzeczywistych kafelków](https://ti4rules.com/compendium/systems/) po numerze kafelka. Obrazy nie są kopiowane ani hostowane w tej aplikacji. W szczególności nie są to grafiki generowane przez AI.

- Nowo tworzone pokoje numerują domy G1-G4 w kierunku zgodnym z ruchem wskazówek zegara. Stare pokoje zachowują swoje wcześniejsze przypisanie pozycji.
- Widma z Creussa otrzymują na planszy Bramę Creuss #17, a ich układ macierzysty #51 znajduje się poza galaktyką.
- Eksport JSON uwzględnia pozycje żetonów pogranicza i osobno węzeł tuneli czasoprzestrzennych.
- Każde wdrożenie Render Free może zresetować nietrwałą bazę SQLite.

Odnośniki do zewnętrznych grafik nie oznaczają udzielenia licencji na ich kopiowanie i rozpowszechnianie.


## Neon PostgreSQL - trwały zapis pokojów

Baza Neon jest włączana ustawieniem sekretnej zmiennej środowiskowej Render
`DATABASE_URL`. Nie dodawaj connection stringa do GitHub, frontendowego
JavaScript ani logów aplikacji. Jeśli zmienna nie jest ustawiona, aplikacja
nadal używa lokalnego SQLite (`TI4_DB_PATH`).

1. W Neon wybierz projekt, gałąź, bazę i rolę; skopiuj connection string
   `postgresql://...?...sslmode=require` (może być pooled dla tej aplikacji).
2. W Render ustaw sekret `DATABASE_URL` dla usługi `ti4-draft-4p`.
3. Uruchom nowy deploy i sprawdź utworzenie pokoju, rezerwację miejsca,
   odświeżenie aplikacji i zachowanie danych po restarcie.
4. W trybie PostgreSQL operacje konkurencyjne korzystają z blokady rekordu
   `SELECT ... FOR UPDATE`.
5. Nieudana łączność z Neon nie przełącza aplikacji po cichu na SQLite.

**Ważne:** istniejące pokoje zapisane w nietrwałej bazie SQLite Render
nie są automatycznie kopiowane do Neon. Przed przełączeniem wyeksportuj
ukończoną mapę do JSON. Nowe pokoje będą zapisywane trwale po wdrożeniu.


## Karty zdolności legendarnych planet (polska instrukcja)

W widoku planet legendarnych program pokazuje nazwę i polski opis zdolności.
Najechanie na nazwę zdolności (albo jej skrót na mapie) wyświetla
oryginalną kartę. W przypadku sterowania klawiaturą działa także focus.

- Kres Nadziei (#66) - Imperialny magazyn broni: 
  "Proroctwo królów", polska instrukcja, strona 7.
- Primor (#65) - Atramentowi:
  "Proroctwo królów", polska instrukcja, strona 10.

Pliki WEBP w `static/cards/` są małymi, oryginalnymi wycinkami
ilustracji kart z dostarczonego przez użytkownika oficjalnego PDF
i nie są generowane przez AI. Prawa do ilustracji gry należą do
Fantasy Flight Games / Asmodee. Nie należy traktować tych plików
jako ogólnie licencjonowanych zasobów graficznych.

Zmiana obejmuje tylko frontend. Nie zmienia zasad gry, API,
rezerwacji miejsc, stanu pokojów ani schematu bazy Neon.
