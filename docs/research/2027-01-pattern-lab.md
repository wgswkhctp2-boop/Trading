# Laboratorium wzorców: sześć strategii, jedno narzędzie (styczeń 2027)

`python -m app.research.lab run` z katalogu `artifacts/trading-intelligence/backend`. Każda strategia
to osobny plik w `app/research/setups/`.

## Zasady

- **Dane:** archiwum Binance do 2026-11-30. Kontrakty wieczyste 392 monet, także upadłych (LUNA, FTT).
  Listę wpisano ręcznie, więc części martwych monet może brakować.
- **Wiele monet:** co poniedziałek 30 monet o największym obrocie, pozycja na tydzień, bez dźwigni,
  koszt 0,10% od każdego kupna i sprzedaży, funding wliczony.
- **Squeeze:** tylko BTC, wejście bez opłaty (zlecenie z limitem, zawsze zrealizowane), wyjście 0,14%.
- Ustawienia strategii spisano przed pierwszym uruchomieniem (`multi_coin_study.py`, `squeeze_study.py`).
- **Zaliczenie:** zysk po kosztach w obu okresach **oraz** „przypadek” poniżej 0,05 / liczba strategii.

## Wynik: żadna strategia nie zaliczyła

| Strategia | 2021–2023 | Obsunięcie | 2024–2026-11 | Obsunięcie | Przypadek |
|---|---|---|---|---|---|
| **trend_both** (obserwować) | 310% | 43% | 63% | 44% | 0,017 |
| trend_long | 256% | 49% | −11% | 41% | 0,005 |
| funding_carry | 248% | 24% | 17% | 55% | 0,017 |
| squeeze_fade | 48% | 21% | −6% | 26% | 0,43 |
| momentum | 29% | 37% | 5% | 48% | 0,21 |
| reversal | −68% | 74% | −79% | 84% | 1,00 |

- **Zmiana kryterium po wynikach:** pierwotnie wystarczał dodatni *średni* tydzień i „przypadek” poniżej
  0,01. `trend_long` to spełnił, choć stracił 11% w drugim okresie. Nowe kryterium wymaga zysku łącznego.
- **`trend_both` zależy od ustawień** (sprawdzone po fakcie): 14 dni daje −47% i 3%, 42 dni 45% i 28%,
  56 dni 107% i 26%, 90 dni 76% i −42%. Bez pięciu najlepszych tygodni „przypadek” rośnie do 0,09.
- Obsunięcie 44% jest dużo większe niż limit 15% konta demo.
- Strategia wymaga krótkich pozycji na około 30 monetach. Nie sprawdzono, czy Revolut X je oferuje.
- Dni ciszy nie zapowiadały większego ruchu BTC: 6,1% wobec 6,6% i 4,8% wobec 4,7% w 7 dni.

## Co dalej

Zostawić sześć plików bez zmian i co miesiąc uruchamiać narzędzie. Ostatnia kolumna pokaże wyniki na
danych, których nikt wcześniej nie widział. To nie jest porada inwestycyjna.
