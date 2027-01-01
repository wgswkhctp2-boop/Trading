# Czy sygnały zarabiają na BTC? (grudzień 2026)

Dane: BTC/USDT z publicznego archiwum Binance, sprawdzone sumami SHA-256. Zastępują BTC/USD
z Gemini, które przez publiczne API udostępnia tylko około 2 tygodni świec 15-minutowych.
Koszt: 0,40% prowizji i 0,05% poślizgu na stronę, czyli 0,90% za wejście i wyjście.

Uruchomienie z katalogu `artifacts/trading-intelligence/backend`:

```sh
python -m app.research.signal_study   # ok. 2 minuty
python -m app.research.slow_trend     # kilkanaście sekund
```

## 1. Sygnały 15-minutowe: brak przewagi

172 307 świec, styczeń 2022 – listopad 2026. Wejście na następnym otwarciu, wyjścia z
`decision/exits.py`. Średni wynik transakcji przed kosztami (1 bps = 0,01%), w nawiasie t:

| Sygnał | 2022–24 | 2025–26 |
|---|---|---|
| Trend Hunter | 0,97 (1,2) | 0,69 (0,9) |
| Pattern Hunter | −0,44 (−0,8) | 0,53 (0,9) |
| Volatility Analyst | −0,37 (−0,3) | 1,08 (0,8) |
| Market Analyst | 0,59 (0,8) | 0,84 (1,1) |
| DecisionEngine | −0,17 (−0,3) | 0,31 (0,4) |

- Żaden wynik nie różni się istotnie od zera. Usunięcie dowolnego sygnału tego nie zmienia.
- Koszt to 90 bps. Nawet wyrocznia, która zna kierunek na 2 godziny naprzód, zarabia z tymi
  wyjściami 36–44 bps, więc po kosztach traci.
- Kontrola metody: sztuczny sygnał trafny w 53% przypadków jest wykrywany (t = 3,0 i 4,2).

## 2. Wolny trend na świecach dziennych: nie pobił kupna i trzymania w okresie sprawdzianu

Cztery zasady i oba okresy ustalono przed pierwszym uruchomieniem. Decyzja raz w tygodniu,
koszty wliczone, pozycje tylko długie. „Przypadek” to odsetek losowych przesunięć tych samych
pozycji w czasie, które dały co najmniej taki sam wskaźnik Sharpe'a.

| Zasada | Zysk 2018-07–2022 | Obsunięcie | Przypadek | Zysk 2023–2026-11 | Obsunięcie | Przypadek |
|---|---|---|---|---|---|---|
| **Kupno i trzymanie** | **159%** | **77%** | – | **258%** | **53%** | – |
| Cena nad średnią 200 dni | 309% | 57% | 0,09 | 85% | 42% | 0,60 |
| Średnia 50 nad 200 dni | 281% | 65% | 0,13 | 61% | 49% | 0,75 |
| Zwrot z 90 dni | 287% | 66% | 0,09 | 72% | 47% | 0,60 |
| Wybicie 55/20 dni | −40% | 60% | 0,81 | 103% | 42% | 0,50 |

- Trzy zasady wygrały w pierwszym okresie, ale żadna w drugim. W drugim okresie wyczucie momentu
  nie było lepsze od losowego.
- Obsunięcia były zwykle mniejsze, bo przez część czasu zasady trzymały gotówkę.
- Wersje z pozycjami krótkimi były gorsze od wersji tylko długich w obu okresach, a w drugim
  wszystkie straciły, mimo że nie policzono kosztów finansowania.
- Wśród dodatkowych ustawień jedno (zwrot z 30 dni) pobiło trzymanie w obu okresach. To jeden z
  siedmiu dodatkowych wariantów, a sąsiedni (60 dni) przegrał w obu, więc nie jest to dowód.
- Po dołączeniu spadku z grudnia 2026 (świece dzienne Gemini do 21 grudnia, sprawdzone po
  poznaniu wyników) kupno i trzymanie daje 177% przy obsunięciu 65%, a zasady 24–103%.

## Ograniczenia

- Jeden instrument i niewiele transakcji w wolnych zasadach (około 1–3 rocznie), więc
  niepewność jest duża.
- BTC wybrano, wiedząc, że mocno wzrósł. To zawyża wynik kupna i trzymania.
- Wybicie 55/20 sprawdzane raz w tygodniu wychodzi z pozycji później niż wersja codzienna.
- Wyniki z przeszłości nie mówią, co zrobi rynek. To nie jest porada inwestycyjna.

## Wniosek

Nie ma podstaw, by handlować tymi sygnałami za prawdziwe pieniądze. Konto demo i limity ryzyka
powinny zostać bez zmian.

## Uzupełnienie ze stycznia 2027: średnia ze 100 dni na koncie demo

Konto demo gra teraz domyślnie zasadą „cena nad średnią 100 dni” (decyzja raz w tygodniu, po
niedzielnym zamknięciu), ze stopem 20% poniżej wejścia. Zasadę i stop ustalono przed tym
uruchomieniem, ale zasada była wcześniej jednym z siedmiu dodatkowych ustawień tego badania.
`python -m app.research.trend_replay` przepuszcza historię przez ten sam kod, co konto demo:

| | 2018-07–2022 | 2023–2026-12-28 |
|---|---|---|
| Kupno i trzymanie | 159%, obsunięcie 77% | 194%, obsunięcie 65% |
| Zasada, całym kapitałem | 454%, obsunięcie 56% | 84%, obsunięcie 41% |
| **Konto demo, Risk Agent wstrzymany** | **453%, obsunięcie 55%** | **83%, obsunięcie 41%** |
| Konto demo, Risk Agent włączony | 11%, obsunięcie 4% | 3%, obsunięcie 2% |
| Transakcje (zyskowne, zamknięte stopem) | 11 (4, 2) | 12 (4, 1) |

- W nowszym okresie zasada zarobiła mniej niż trzymanie, przy mniejszym obsunięciu. Przewaga nie
  jest potwierdzona.
- Domyślnie Risk Agent jest na tym koncie wstrzymany, a pozycja zajmuje całe konto. Z limitem
  0,5% i stopem 20% pozycja to około 2,5% konta, więc konto prawie się nie rusza
  (`--risk-agent on`).
- „Przypadek” (odsetek losowych przesunięć nie gorszych od zasady): 0,05 do 2022 roku i 0,52
  od 2023 do listopada 2026.
- Większość transakcji traci. Wynik zależy od kilku długich trendów.
- Ciaśniejszy stop 10% wypadł w obu okresach lepiej, ale sprawdzono to po fakcie, więc go nie
  przyjęto.
