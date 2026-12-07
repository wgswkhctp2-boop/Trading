from dataclasses import dataclass
from typing import Literal

Sentiment = Literal["SUPPORT", "CAUTION", "NEUTRAL"]


@dataclass(frozen=True)
class Verdict:
    """One agent's contribution to the composite research signal.

    ``bias`` runs from -1 (strong short) through 0 (no directional view) to +1
    (strong long). ``confidence`` is 0-100 and mirrors the API signal scale.
    """

    agent_id: str
    agent_name: str
    bias: float
    confidence: float
    rationale: str
    sentiment: Sentiment
    # Multiplier applied to the composite (risk gate damps, critic trims).
    # Kept separate from ``bias`` so a non-directional agent never votes.
    influence: float = 1.0
