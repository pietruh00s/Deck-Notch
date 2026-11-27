# Deck Notch

Plugin [Decky Loader](https://github.com/SteamDeckHomebrew/decky-loader) dla Steam Decka. Wyświetla w grze
pływający pasek („notch”) u góry ekranu:

- **FPS**, opcjonalnie rozbity na FPS bazowy i FPS z generowaniem klatek (FSR 3 / DLSS FG / Lossless Scaling),
  plus znacznik `FSR`, gdy działa skalowanie gamescope,
- **TDP**: bieżący pobór mocy APU, opcjonalnie z limitem,
- **baterię**: procent, ikona z piorunem przy ładowaniu, pozostały czas (do rozładowania albo do pełna),
- **zegar** (24h / 12h).

Ustawienia w Quick Access Menu, w natywnych kontrolkach SteamOS: przezroczystość, zaokrąglenie, rozmiar,
pozycja, kolory tła / tekstu / akcentu, kolorowe etykiety sekcji, widoczność poszczególnych danych
oraz to, czy pasek ma być widoczny poza grą.

## Instalacja

1. Pobierz `deck-notch.zip` z [Releases](../../releases).
2. Na Decku: Decky → Ustawienia → Developer → **Install plugin from ZIP**.

## Jak to działa

| Element | Źródło |
|---|---|
| Pasek | `notch_overlay.py` – osobny proces (systemowy `python3`), okno X11 z atrybutem `GAMESCOPE_EXTERNAL_OVERLAY` (ten sam mechanizm co MangoHud), rysowany cairo przez `ctypes`. Bez zależności spoza SteamOS. |
| FPS | Czasy klatek wysyłane przez gamescope do mangoapp (kolejka SysV), łącznie ze strumieniami per ekran. |
| TDP | `hwmon` amdgpu: `power1_average` / `power1_input`, limit `power1_cap` / `power2_cap`. |
| Bateria | `/sys/class/power_supply/BAT*`, czas wygładzany średnią kroczącą. |
| „Tylko w grze” | Frontend śledzi uruchomione aplikacje (`SteamClient.GameSessions`) i przekazuje stan do nakładki. |

Backend (`main.py`) trzyma ustawienia i uruchamia nakładkę ponownie, jeśli padnie.

### Ograniczenia

- Generowania klatek nie da się wykryć z zewnątrz: mierzony FPS zawiera klatki wygenerowane, a FPS bazowy
  liczony jest z mnożnika ustawionego ręcznie w pluginie.
- Gdy jednocześnie włączona jest nakładka wydajności Steama, obie dzielą się wiadomościami gamescope.
  FPS w pasku zostaje poprawny, ale wykres czasu klatek Steama ma mniej punktów.

## Budowanie

Wymaga Node.js 20+.

```sh
npm ci
npm run build
```

Na Windows `./package.ps1` buduje i pakuje `out/deck-notch.zip`. CI (GitHub Actions) buduje paczkę przy
każdym pushu, a po wypchnięciu taga `v*` dołącza ją do release'u.

Logi na Decku: `~/homebrew/logs/deck-notch/`.

## Licencja

BSD-3-Clause, na bazie [decky-plugin-template](https://github.com/SteamDeckHomebrew/decky-plugin-template).
