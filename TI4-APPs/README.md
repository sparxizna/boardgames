# Twilight Imperium IV - wspólny draft 4 graczy

Niezależny prototyp multiplayer bazujący na poprzednim demonstratorze HTML. Nie jest forkiem TI4 Lab.

## Funkcje

- Jeden link do pokoju dla czterech graczy.
- Rezerwowanie miejsca przez wpisanie imienia i przycisk **Zarezerwuj**.
- Każde miejsce chronione osobnym 256-bitowym tokenem zapisanym w `localStorage` przeglądarki; zajętego miejsca nie można ponownie zarezerwować.
- Każdy gracz widzi tylko swoje **3 wylosowane rasy**, wybiera jedną; rasy nie powtarzają się między przydziałami.
- Organizator uruchamia budowanie galaktyki, gdy wszyscy wybrali rasy.
- Pełna mapa dla 4 osób: Mecatol Rex + 4 układy macierzyste + 32 heksy, bez korytarzy nadprzestrzennych.
- Każdy gracz otrzymuje 5 niebieskich i 3 czerwone przykładowe heksy; może układać je tylko w swojej turze (kolejność węża).
- Synchronizacja widoku przez polling co około 2 sekundy, niezależnie od przeglądarki.
- Zapis do SQLite, eksport JSON, reset i zwolnienie miejsca przez organizatora.

**Ograniczenia demonstratora:** katalog heksów nadal jest przykładowy i nie odwzorowuje pełnego zestawu rzeczywistych kafelków TI4/Proroctwo królów. Nie ma logowania kontem, historii cofania ruchów, filtra legalności sąsiadujących anomalii ani niezależnej weryfikacji tożsamości poza tokenem rezerwacji miejsca. Kto pierwszy zajmie *wolne miejsce*, ten otrzymuje prawo do tego miejsca, ale nie zyskuje prawa do wyboru ras pozostałych graczy. Połączenie HTTP poza localhost nie jest szyfrowane.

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

**Uwaga dotycząca zasad gry:** Ten prototyp nie zawiera kompletnego katalogu oficjalnych kafelków z gry podstawowej i Proroctwa królów. Kafelki są przykładowe, a ich numery i nazwy nie powinny służyć do przygotowania fizycznej rozgrywki. Interfejs testuje tylko wybór ras, rezerwacje miejsc i mechanikę mapy bez korytarzy.

Aplikacja nie zawiera PDF-ów z instrukcjami i nie publikuje żadnych materiałów z repozytorium poza kodem w `TI4-APPs`.
