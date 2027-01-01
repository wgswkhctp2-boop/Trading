# Wejście, gdy zgadza się kilka sygnałów (styczeń 2027)

## Zasady spisane przed pierwszym uruchomieniem

- **Pomysł:** otwierać pozycję w każdy dzień, w którym zgadza się kilka sygnałów, a nie raz w
  tygodniu na podstawie jednego.
- **Cztery sygnały dzienne**, z ustawieniami z badania z grudnia 2026, bez nowego dobierania:
  cena nad średnią 100 dni; średnia 50 nad średnią 200 dni; dodatni zwrot z 90 dni; wybicie 55/20
  dni (włącza się powyżej maksimum z 55 dni, wyłącza poniżej minimum z 20 dni).
- **Wejście:** zgadzają się co najmniej 3 z 4. **Wyjście:** zostaje najwyżej 1. Przy 2 pozycja się
  nie zmienia, żeby nie płacić za ciągłe zmiany.
- **Termin:** decyzja codziennie po zamknięciu świecy (00:00 UTC), transakcja na następnym
  otwarciu. Tylko long, bez dźwigni, koszt 0,45% na stronę.
- **Dane:** BTC/USDT i ETH/USDT z Binance. Okresy: od 2018-07-02 do 2022 i od 2023 do 2026-12-30.
- **Sukces:** w **obu** okresach na BTC wskaźnik Sharpe'a wyższy niż przy trzymaniu **oraz**
  „przypadek” poniżej 0,05. ETH to dodatkowy sprawdzian.
- **Porównanie:** obecna zasada konta demo (średnia 100 dni raz w tygodniu).
- **Tylko informacyjnie:** wejście przy 2 lub 4 sygnałach, wyjście od razu poniżej 3, decyzja raz w
  tygodniu.
- **Ostrzeżenie:** te same dane BTC były już użyte w wielu testach, a wyniki pojedynczych sygnałów
  są znane. Dobry wynik byłby więc słabym dowodem.

# Wynik: brak dowodu, ale rozsądna alternatywa

`python -m app.research.consensus_study` z katalogu `artifacts/trading-intelligence/backend`.

| BTC, całym kapitałem | 2018-07–2022 | Obsunięcie | Przypadek | 2023–2026-12 | Obsunięcie | Przypadek |
|---|---|---|---|---|---|---|
| Kupno i trzymanie | 158% | 77% | – | 188% | 65% | – |
| **3 z 4, wyjście przy 1** | 362% | 64% | 0,07 | 156% | 34% | 0,16 |
| Średnia 100 dni raz w tygodniu | 454% | 56% | 0,05 | 84% | 41% | 0,35 |

- Sharpe był wyższy niż przy trzymaniu w obu okresach (0,93 wobec 0,66 i 0,85 wobec 0,80), ale
  „przypadek” nie zszedł poniżej 0,05. Kryterium niespełnione.
- Wynik zależy od szczegółów: w drugim okresie warianty dały od 52% do 162%.
- Na ETH: 525% wobec 162% i 34% wobec 27%, przypadek 0,13 i 0,31, w drugim okresie Sharpe niższy
  niż przy trzymaniu.
- Sygnały są do siebie podobne, więc ich zgodność daje mało nowej informacji. Transakcji jest
  mniej niż w starej zasadzie (około 1–2 rocznie), mimo codziennej decyzji.
- Konto demo z limitami 2% / 4% / 15% (`python -m app.research.daily_replay`): 46% i 13%,
  obsunięcie 14% i 4%, 6 i 8 transakcji.

Konto demo używa tej zasady na życzenie właściciela, jako eksperymentu. To nie jest porada
inwestycyjna.
