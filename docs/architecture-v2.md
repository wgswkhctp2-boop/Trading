# AI Trading Intelligence — Architektura v2

Status: propozycja (do akceptacji)
Kierunek: A — system nastawiony na wynik (edge), LLM zminimalizowany w runtime i traktowany jako rzadki, doradczy element.

## 1. Powody zmiany (krótko)

Szkic v1 (8 agentów LLM w każdym cyklu 15m) daje ~700 wywołań modeli dziennie, o latencji zależnej od API i niskim determinizmie. Większość pracy tych agentów to deterministyczne obliczenia na seriach cenowych (trend, zmienność, struktura, wzorce) — a to jest robota dla kodu, nie dla LLM.

v2 przenosi analizę i decyzję do kodu, a LLM zostawia tam, gdzie czyta nieustrukturyzowane dane i doradza: Critic (jako jedyny opcjonalny LLM w ścieżce) i Debata (offline).

Zysk: latencja w ms, determinizm, koszt inference spada o 2–3 rzędy wielkości, a system staje się testowalny.

## 2. Zasady (niezmienniki)

- Kod liczy, LLM interpretuje. Analityka rynkowa jest funkcją NA (cenach); nie jest wywołaniem modelu.
- Decyzja powstaje w regule, nie w narracji. DecisionEngine to deterministyczna reguła; LLM może tylko obniżyć pewność albo zawetować, nigdy podnieść.
- RiskGate jest kodem i ma absolutne veto. Limity 0.5% per trade, 2% dziennie nie są zdaniem modelu.
- Fail-closed. Brak/zły sygnał → HOLD. Błąd agenta → HOLD, nie zgadywanie.
- LLM w runtime domyślnie wyłączony (`AGENTS_ENABLED=false`).
- Debata jest offline. Nie jest dostępna przez HTTP ani w pętli decyzyjnej.
- Kontrakt jako źródło prawdy. Zmiany idą przez `openapi.yaml` + `domain/schemas.py` razem.

## 3. Co zostaje, co się zmienia, co znika

| Element | Zmiana |
|---|---|
| `lib/api-spec/openapi.yaml`, Orval, klient React/Zod | zostaje bez zmian |
| Frontend (React, Vite, ekrany) | zostaje; ekran „Agent desk" = desk modułów analitycznych |
| FastAPI, `router.py`, `/api/trading/*` | zostaje; opcjonalnie dochodzi endpoint pipeline'u |
| `core/settings.py` + fail-closed granice DEMO | zostaje; + `AGENTS_ENABLED=false` |
| `domain/ports.py` | zostaje i rozszerzone: SignalSource, DecisionEngine, RiskGate, ExecutionSink |
| `domain/schemas.py` | się zmienia: Signal, Decision, Verdict, RegimeMap, VolatilityState |
| `services/demo_trading.py` | zostaje jako fake-implementacja portów |
| `agents/registry.py` | zostaje jako metadane UI; nie jest źródłem sygnałów |
| `connectors/mt5.py` | zostaje fail-closed; docelowo implementacja ExecutionSink |
| 8 agentów LLM co cykl | znika — to jest przedmiot przeprojektowania |

## 4. Architektura docelowa

### 4.1 Warstwa analityczna (kod, bez LLM)

```
backend/app/analytics/
  features.py      # EMA, ADX, ATR, ROC, realized vol, band width, sesja, spread
  structure.py     # RegimeMap: trend_up | trend_down | range | expansion | contraction
  trend.py         # Signal (Trend Hunter)
  volatility.py    # VolatilityState + Signal (Volatility Analyst)
  patterns.py      # Signal + patterns_detected; WALIDACJA kodem (engulfing itd.)
  context.py       # sesja, płynność, poziomy
```

### 4.2 Warstwa decyzyjna

```
backend/app/decision/
  engine.py        # DecisionEngine = reguła:
                   #   wejście: Signal[], RegimeMap, VolatilityState, stan konta
                   #   wyjście: Decision
                   #   reguła: ważona suma conviction po direction, próg wejścia,
                   #            HOLD gdy brak lub sprzeczne sygnały
  risk_gate.py     # RiskGate = kod: 0.5% / 2%, downsizing (vol multiplier),
                   #   veto bez odwołania; wyjście: Verdict
  llm_critic.py    # OPCJONALNY (flaga AGENTS_ENABLED, domyślnie false).
                   #   Tylko na kandydata do trade'u; może TYLKO obniżyć confidence / zawetować.
```

### 4.3 Pipeline

```
cykl (15m)
  │
  ├─ analytics.compute(ohlcv) ──► Signal[] + RegimeMap + VolatilityState   (ms, kod)
  │
  ├─ decision.engine.decide(...) ──► Decision {ENTER_LONG|ENTER_SHORT|HOLD}
  │
  ├─ if Decision != HOLD:
  │     ├─ (opcja, flaga) llm_critic.review(Decision, sygnały)
  │     └─ risk_gate.check(Decision, account) ──► Verdict
  │
  └─ verdict.approved → ExecutionSink (DemoSink teraz; MT5 później)
```

### 4.4 Debata i badania (offline)

```
backend/app/research/
  backtest.py      # Strategy Runner: offline, na danych historycznych
  debate.py        # Debata cross-provider: wywoływana ręcznie na próbkach,
                   #   zapisuje wnioski jako adnotację do decyzji
```

## 5. Kontrakty (szkic do uściślenia w domain/schemas.py)

**Signal**

- agent_id, cycle_id, symbol, ts
- direction: LONG | SHORT | NEUTRAL
- conviction: 0.0–1.0 (na start interpretowane jako ranking, nie prawdopodobieństwo)
- horizon: np. „15m–2h"
- regime_ok: bool
- evidence: 1–5 zdań
- invalidation: {price_level, condition}
- data_quality: OK | DEGRADED | STALE
- prompt_version / module_version

**RegimeMap** (Market Analyst)

- structure: trend_up | trend_down | range | expansion | contraction
- key_levels: [price]
- atr_pct, session

**VolatilityState** (Volatility Analyst)

- regime: low | normal | high | extreme
- expansion: bool
- band_width_pct
- size_multiplier (0.25–1.0) — wyliczane przez RiskGate

**Decision** (DecisionEngine)

- action: ENTER_LONG | ENTER_SHORT | HOLD
- confidence: 0.0–1.0
- cited_signals: [agent_id]
- rationale: 1–3 zdania
- requires_critic: bool

Uwaga kontraktowa: Decision nie niesie size. Size powstaje w RiskGate:
`size = 0.5% * equity * vol_multiplier` (a nie „Master proponuje, Risk zmniejsza").

**Verdict** (RiskGate)

- approved: bool
- final_size: 0..0.5% equity
- reasons: [str]
- veto_reason: str | null

## 6. Granice bezpieczeństwa

Zostają:

- `DEMO_MODE=true`
- `TRADING_EXECUTION_ENABLED=false`
- FastAPI nie startuje w innym układzie
- `connectors/mt5.py` fail-closed

Dochodzą:

- `AGENTS_ENABLED=false` — wyłączone domyślnie wszelkie wywołania LLM w runtime
- `DEBATE_OFFLINE=true` — Debata niedostępna przez HTTP
- Brak nowego endpointu składania zleceń. ExecutionSink istnieje jako protokół, ale w demo implementuje go DemoSink, nie MT5.

## 7. Etapy wdrożenia

| Etap | Co | Kryterium zakończenia |
|---|---|---|
| 0 | bieżące demo, bez zmian | — |
| 1 | schematy Signal, RegimeMap, VolatilityState w schemas.py + openapi.yaml; testy walidacji | schematy się kompilują, Orval regeneruje bez błędów |
| 2 | analytics/features.py, trend.py, volatility.py, structure.py | deterministyczne testy na próbce OHLCV; te same wejścia → te same wyjścia |
| 3 | analytics/patterns.py z walidacją kodową | zgłoszenie wzorca niezgodne z danymi jest odrzucane i logowane |
| 4 | decision/engine.py (reguła) | backtest na danych demo; log decyzji HOLD/Trade jest odtwarzalny |
| 5 | decision/risk_gate.py | testy: limit 0.5%, limit dzienny 2%, downsizing nie przekracza limitu, veto działa bez Mastera |
| 6 | pełny pipeline pod endpointem (POST /api/trading/pipeline/run, opcjonalnie) | odpowiedź zawiera Decision + Verdict, wszystko z dataLabel: SIMULATED |
| 7 | decision/llm_critic.py za flagą, porównanie z włączonym i wyłączonym | koszt/dzień i wpływ na decyzje zmierzone |
| 8 | research/debate.py offline | działanie na próbkach, zapis adnotacji do logu |

## 8. Testy i kryteria sukcesu

Bez tego v2 jest tylko ładnie napisana:

- Jednostkowe: każda funkcja analityczna jest deterministyczna (ten sam input → ten sam output). Wersjonowanie: brak zależności od „nastroju" modelu.
- Backtest: DecisionEngine + RiskGate na danych historycznych → metryki (trafność, drawdown, Sharpe vs benchmark, liczba HOLD/trade).
- Kontrast: porównanie „kod sam" vs „kod + Critic" na tym samym okresie.
- Kierunek A: jeśli Critic/Debata nie poprawiają mierzalnych metryk — wyłączyć je i zostawić jako narzędzie badawcze.

## 9. Pytania otwarte (do rozstrzygnięcia przed Etapem 4)

- Cykl: 15 minut? (Czy inny?)
- Reguła wpływu agentów w DecisionEngine — wagi na start wszystkie równe, czy wstępnie: Trend Hunter 0.35, Volatility 0.25, Market Analyst (tylko kontekst) 0.10, Pattern 0.30? Do ustalenia z backtestu.
- Strategia w różnej zmienności — size_multiplier w VolatilityState ma być ustawiany 1.0/0.5/0.25 przy normal/high/extreme.
- Jak reprezentowane jest „account" w demo? (portfel jest deterministyczny — czy w v2 to AccountState z fake-generatora, czy zmienna sesyjna?)

## 10. Czego ten dokument nie jest

To nie jest plan wygenerowania kodu agentów LLM w stylu LangGraph. To dokument decyzyjny — źródło prawdy dla implementacji v2, w tym samym rodzaju co opis demo w repo („demo-only, fail-closed").

## 11. Decyzje implementacyjne (przyjęte w pierwszej implementacji)

Pytania z sekcji 9 rozstrzygnięto wartościami domyślnymi z tego dokumentu; wszystkie są stałymi w kodzie i mają zostać zweryfikowane backtestem.

- **Cykl:** 15 minut (`PIPELINE_INTERVAL = "15m"`).
- **Wagi:** Trend Hunter 0.35, Pattern Hunter 0.30, Volatility Analyst 0.25, Market Analyst 0.10 (`decision/engine.py`).
- **size_multiplier:** low/normal 1.0, high 0.5, extreme 0.25 (`decision/risk_gate.py`; `VolatilityState.sizeMultiplier` jest liczony tą samą funkcją, ale RiskGate liczy go ponownie z `regime` i nie ufa polu).
- **Konto w demo:** `AccountState` z deterministycznego fake-generatora (`DemoTradingService.get_account_state`).
- **Decision:** kierunek + confidence, bez size (zgodnie z sekcją 5).
- **Nazwy pól w API:** camelCase (`agentId`, `regimeOk`, …), zgodnie z istniejącym kontraktem; sekcja 5 używa snake_case tylko jako szkicu.
- **Limity RiskGate:** `riskPerTradePercent` i `dailyLossLimitPercent` z ustawień są obcinane do twardych 0.5% / 2%; ustawienia mogą limity tylko zaostrzyć.
- **Critic:** `claude-haiku-5-5` (zmienna `CRITIC_MODEL`); błąd lub brak odpowiedzi Critica = weto (fail-closed).
- **Prawdziwe ceny EUR/USD (opcja):** `MARKET_DATA_SOURCE=capital` podłącza `CandleSource` z konta demo Capital.com, tylko do odczytu, z oznaczeniem `LIVE_PRICES`. Awaria źródła = błąd 503, nigdy ceny symulowane. Konto i wykonanie zostają symulowane.
- **Paper trading (opcja):** `python -m app.paper.run` podłącza ten sam pipeline do `PaperBroker` (symulowane konto 10 000 USD, ceny BTC/USD z publicznego API Gemini albo z CSV). `ExecutionSink.submit` dostaje dodatkowo `RegimeMap`, bo stop zależy od ATR. API nadal używa `DemoSink`. Reguły wyjścia są wspólne z backtestem (`decision/exits.py`).
