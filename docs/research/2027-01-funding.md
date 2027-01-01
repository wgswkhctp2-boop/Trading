# Czy wysoki funding ostrzega przed spadkiem BTC? (styczeń 2027)

## Zasady spisane przed pierwszym uruchomieniem

- **Hipoteza:** bardzo wysoki funding oznacza tłok na longach, więc kolejne 7 dni są słabsze.
- **Dane:** BTC/USDT z archiwum Binance: funding kontraktu wieczystego i świece dzienne spot.
  Od 2020-01 do 2026-11, sprawdzane sumami SHA-256.
- **Sygnał:** suma fundingu z dnia UTC jest ściśle wyższa niż 90. percentyl z poprzednich 365 dni.
- **Pozycja:** zawsze long BTC, a po sygnale gotówka przez 7 dni od następnego otwarcia.
  Kolejny sygnał liczy 7 dni od nowa. Bez pozycji krótkich i bez dźwigni.
- **Koszt:** 0,45% na stronę, jak w poprzednich badaniach.
- **Okresy:** 2021–2023 i 2024–2026-11. Rok 2020 służy tylko do wyliczenia progu.
- **Sukces:** w **obu** okresach wskaźnik Sharpe'a po kosztach jest wyższy niż przy kupnie i
  trzymaniu **oraz** „przypadek” jest poniżej 0,05. W każdym innym razie: brak dowodu.
- **Przypadek:** odsetek 2000 losowych przesunięć tych samych pozycji w czasie, które dały co
  najmniej taki sam wskaźnik Sharpe'a.
- **Tylko informacyjnie, bez wpływu na werdykt:** progi 80 i 95, przerwy 3 i 14 dni, wynik bez
  kosztów oraz średni zwrot z 7 dni po sygnale.
- To pierwsza z czterech zaplanowanych hipotez (dalej: ETF-y, stablecoiny, MVRV).

# Wynik: brak dowodu

Uruchomienie z katalogu `artifacts/trading-intelligence/backend`:
`python -m app.research.funding_study` (około pół minuty). Główny wynik potwierdzono osobnym
obliczeniem w pandas.

| Zasada | Zysk 2021–23 | Obsunięcie | Sharpe | Przypadek | Zysk 2024–2026-11 | Obsunięcie | Sharpe | Przypadek |
|---|---|---|---|---|---|---|---|---|
| **Kupno i trzymanie** | **45%** | **77%** | **0,52** | – | **41%** | **53%** | **0,48** | – |
| **Próg 90, przerwa 7 dni** | −18% | 77% | 0,18 | 0,89 | −7% | 50% | 0,15 | 0,86 |
| Próg 80, przerwa 7 dni | 9% | 76% | 0,33 | 0,52 | −25% | 56% | −0,05 | 0,87 |
| Próg 95, przerwa 7 dni | 4% | 77% | 0,32 | 0,76 | −17% | 55% | 0,07 | 0,96 |
| Próg 90, przerwa 3 dni | −11% | 77% | 0,23 | 0,87 | 1% | 53% | 0,22 | 0,77 |
| Próg 90, przerwa 14 dni | −38% | 77% | 0,01 | 0,95 | 29% | 50% | 0,41 | 0,43 |

- Zasada przegrała z trzymaniem w obu okresach, także bez kosztów (−12% i 3%).
- Średni zwrot z 7 dni po sygnale był wyższy niż po innych dniach: 0,99% wobec 0,53% i 1,95%
  wobec 0,29%. To odwrotność hipotezy.
- **To nie jest dowód na zasadę odwrotną.** Zauważono ją po fakcie, a sygnały układają się w
  kilkanaście epizodów (8 i 10 wyjść z pozycji), głównie na początku 2021 i 2024 roku.
- Obsunięcie prawie się nie zmieniło, więc funding nie zadziałał też jako filtr ryzyka.

Wniosek: nie dodawać tego filtra do strategii. To nie jest porada inwestycyjna.
