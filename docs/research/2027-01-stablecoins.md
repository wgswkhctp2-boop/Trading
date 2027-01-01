# Czy wzrost podaży stablecoinów zapowiada wzrost BTC? (styczeń 2027)

## Zasady spisane przed pierwszym uruchomieniem

- **Hipoteza:** szybszy wzrost podaży USDT i USDC to świeży kapitał, więc BTC rośnie potem mocniej.
- **Dane:** podaż USDT + USDC z archiwum Coin Metrics na GitHubie (przypięta wersja, SHA-256) i
  świece dzienne BTC/USDT z Binance.
- **Sygnał:** łączna podaż wzrosła w 30 dni o ponad 1%.
- **Pozycja:** long BTC, gdy sygnał jest włączony, w innym razie gotówka. Bez pozycji krótkich i
  bez dźwigni.
- **Termin:** decyzja raz w tygodniu. Pozycja od poniedziałkowego otwarcia korzysta z danych
  najpóźniej z soboty, bo podaż z danego dnia jest publikowana dopiero następnego dnia.
- **Koszt:** 0,45% na stronę, jak w poprzednich badaniach.
- **Okresy:** 2019–2022 oraz od 2023 do 23 maja 2026, gdzie kończą się dane.
- **Sukces:** w **obu** okresach wskaźnik Sharpe'a po kosztach jest wyższy niż przy kupnie i
  trzymaniu **oraz** „przypadek” jest poniżej 0,05. W każdym innym razie: brak dowodu.
- **Przypadek:** odsetek 2000 losowych przesunięć tych samych pozycji w czasie, które dały co
  najmniej taki sam wskaźnik Sharpe'a.
- **Tylko informacyjnie, bez wpływu na werdykt:** progi 0% i 2%, okna 14 i 60 dni, samo USDT,
  wynik bez kosztów oraz średni zwrot tygodniowy przy włączonym i wyłączonym sygnale.
- **Znane wady danych, zauważone przed testem:** podaż USDT spada 20 czerwca 2022 o 14% w jeden
  dzień. Zostaje bez poprawiania. Dane mogły być korygowane po publikacji.
- To druga z czterech zaplanowanych hipotez. Pierwsza, funding, nie dała dowodu.

# Wynik: brak dowodu, ale blisko

Uruchomienie z katalogu `artifacts/trading-intelligence/backend`:
`python -m app.research.stablecoin_study`. Główny wynik potwierdzono osobnym obliczeniem w pandas.

| Zasada | Zysk 2019–22 | Obsunięcie | Sharpe | Przypadek | Zysk 2023–2026-05 | Obsunięcie | Sharpe | Przypadek |
|---|---|---|---|---|---|---|---|---|
| **Kupno i trzymanie** | **343%** | **77%** | **0,88** | – | **353%** | **50%** | **1,18** | – |
| **30 dni > 1%** | 826% | 54% | 1,19 | 0,06 | 262% | 31% | 1,20 | 0,12 |
| 30 dni > 0% | 807% | 58% | 1,17 | 0,05 | 406% | 36% | 1,35 | 0,06 |
| 30 dni > 2% | 588% | 59% | 1,09 | 0,11 | 10% | 42% | 0,25 | 0,74 |
| 14 dni > 1% | 447% | 58% | 1,00 | 0,14 | 71% | 28% | 0,68 | 0,41 |
| 60 dni > 1% | 1073% | 53% | 1,27 | 0,04 | 308% | 35% | 1,23 | 0,15 |
| Samo USDT, 30 dni > 1% | 373% | 73% | 0,94 | 0,16 | 212% | 37% | 1,09 | 0,27 |

- Sharpe był wyższy niż przy trzymaniu w obu okresach, ale „przypadek” (0,06 i 0,12) nie zszedł
  poniżej ustalonego progu 0,05. Progu nie zmieniamy po fakcie.
- W drugim okresie zysk był niższy niż przy trzymaniu, a Sharpe prawie taki sam (1,20 i 1,18).
- Obsunięcie spadło w obu okresach: z 77% do 54% i z 50% do 31%. Częściowo wynika to z tego, że
  zasada trzymała gotówkę przez 29% i 39% czasu.
- Przewaga z pierwszego okresu pochodzi głównie z 2022 roku: −5% wobec −64% przy trzymaniu.
  W 2023 roku zasada była w rynku tylko przez 25% czasu i zarobiła 112% wobec 156%.
- Średni zwrot tygodniowy: 2,02% przy włączonym i −1,02% przy wyłączonym sygnale, a w drugim
  okresie 1,56% i 0,33%. Kierunek zgodny z hipotezą.
- W drugim okresie wynik mocno zależy od ustawień: od 10% do 406%. Wejść było tylko 10 i 12.
- Wersja z progiem 0% wypadła lepiej, ale wybranie jej teraz byłoby dopasowaniem do danych.

Wniosek: za mało na dodanie do strategii. Warto sprawdzić tę samą, niezmienioną zasadę na
danych po 23 maja 2026, których ten test nie widział. To nie jest porada inwestycyjna.

# Pogłębienie: pytania spisane przed uruchomieniem

Te same dane, okresy, koszty i opóźnienie. Zasada 30 dni > 1% pozostaje bez zmian. Dane BTC
zostały już raz użyte, więc pytania 2–4 mogą zasadę osłabić, ale nie mogą jej udowodnić.

1. **Czy działa na ETH?** Ta sama zasada na ETH/USDT. Kryterium jak dla BTC: w obu okresach
   Sharpe powyżej trzymania i przypadek poniżej 0,05. ETH jest mocno związany z BTC, więc to
   tylko częściowo niezależny sprawdzian.
2. **Czy zależy od doboru liczb?** Średnia pozycja z 20 ustawień naraz: okna 14, 30, 45, 60 i 90
   dni, progi 0, 0,5, 1 i 2%. Kryterium: przypadek poniżej 0,05 w całym okresie 2019–2026-05.
3. **Czy to nie jest ukryty trend ceny?** Tygodnie dzielimy na te z BTC powyżej i poniżej średniej
   z 200 dni. W każdej grupie porównujemy tydzień z sygnałem i bez niego. Kryterium: po takim
   podziale różnica jest dodatnia, a przypadek (przesunięcia sygnału) poniżej 0,05 w całym okresie.
4. **Czy mniejsze obsunięcie to coś więcej niż trzymanie gotówki?** Odsetek losowych przesunięć
   tych samych pozycji z obsunięciem nie większym niż w zasadzie. Kryterium: poniżej 0,05 w obu
   okresach.
5. **Co jest pierwsze?** Tylko informacyjnie: korelacja wzrostu podaży z 30 dni ze zwrotem BTC z
   poprzednich i z następnych 30 dni.

**Werdykt:** zasada zostaje kandydatem do konta demo tylko, gdy spełni kryteria 1, 2 i 3.

# Dane po 23 maja 2026: zasady spisane przed uruchomieniem

- Ta sama zasada 30 dni > 1%, decyzja w poniedziałek, ten sam koszt, BTC/USDT z Binance.
- **Podaż z DefiLlama**, bo archiwum Coin Metrics kończy się 23 maja. DefiLlama datuje ten sam stan
  o dzień później (sprawdzone na wspólnych latach), więc poniedziałkowa decyzja używa wartości
  z datą niedzielną. W latach 2019–2026 oba źródła dawały ten sam sygnał w 86–92% tygodni.
- **Okres:** od poniedziałku 25 maja do 30 grudnia 2026.
- **Kryterium:** zysk wyższy i obsunięcie mniejsze niż przy trzymaniu. Spełnienie **nie jest
  dowodem**: to około 7 miesięcy i jeden epizod. Niespełnienie osłabia zasadę.
- **To nie jest w pełni ślepy test:** z wcześniejszego badania wiadomo, że BTC w tym czasie spadł, a
  przy porównaniu źródeł widać już było, że sygnał był przeważnie wyłączony.
- **Informacyjnie:** pierwotny test 2019–2026-05 powtórzony na podaży z DefiLlama.

# Wynik pogłębienia: zasada niepotwierdzona

Uruchomienie: `python -m app.research.stablecoin_checks` i `python -m app.research.stablecoin_later`.

| Pytanie | Wynik | Szczegóły |
|---|---|---|
| 1. ETH | nie | Przypadek 0,11 i 0,26. Po 2023 roku 78% wobec 71% i większe obsunięcie (67% wobec 64%) |
| 2. Średnia z 20 ustawień | nie | Przypadek 0,13. Po 2023 roku 208% wobec 353% |
| 3. Nie tylko trend ceny | tak, ledwo | +2,1% tygodniowo w ramach trendu, przypadek 0,048. Osobno w okresach 0,065 i 0,106 |
| 4. Obsunięcie | nie | 0,01 w latach 2019–2022, ale 0,19 po 2023 roku |

- Korelacja wzrostu podaży ze zwrotem BTC z **poprzednich** 30 dni to 0,25 i 0,18, a z
  **następnych** 0,20 i −0,07. W nowszym okresie podaż raczej szła za ceną, niż ją wyprzedzała.
- **Dane po 23 maja 2026:** zasada 0,1%, trzymanie −38,2%; obsunięcie 6% wobec 50%. Kryterium
  spełnione, ale to jeden spadek, jedna transakcja i 94% czasu w gotówce.
- **Ta sama zasada na podaży z DefiLlama:** 1840% w latach 2019–2022 (zamiast 826%) i 211% od
  2023 (zamiast 262%). Największa różnica to marzec 2020: jedno źródło kazało wtedy wyjść, drugie
  zostać. DefiLlama ma dla 2019 roku tylko około 35% podaży, więc jej wyniku z pierwszego okresu
  nie należy używać. Nie jest to błąd dat: dodatkowy tydzień opóźnienia prawie nic nie zmienia.
- Sprostowanie: jednodniowe przesunięcie dat między źródłami jest wyraźne dopiero od 2023 roku.

**Werdykt:** kryteria 1 i 2 niespełnione, więc zasada nie wchodzi do strategii. Można ją zapisywać
obok konta demo jako obserwację, bez wpływu na pozycje. To nie jest porada inwestycyjna.
