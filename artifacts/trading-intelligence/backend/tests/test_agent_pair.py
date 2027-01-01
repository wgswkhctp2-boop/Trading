"""Agent pair: code keeps the last word over both agents. No network, no AI service."""

import json
import tomllib
from datetime import date

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("pandas")

from app.research import agent_pair, lab  # noqa: E402
from tests.test_pattern_lab import market  # noqa: E402

TODAY = date(2027, 1, 1)


def proposal(name="quiet_winners", **rule):
    parts = [
        {"feature": "return", "days": 28, "weight": 1},
        {"feature": "volatility", "days": 30, "weight": -0.5},
    ]
    return {
        "name": name,
        "idea": "Steady risers keep rising because buyers are slow.",
        "rule": {"signal": "blend", "parts": parts, "each_side": 6, "coins": 30} | rule,
    }


def scripted(*answers):
    """Plays back answers in order and records who was asked."""
    queue, asked = list(answers), []

    def ask(model, system, message):
        asked.append((model, message))
        return queue.pop(0)

    return ask, asked


def built(*proposals):
    return "```json\n" + json.dumps({"proposals": list(proposals)}) + "\n```"


def verdict(v, note="because"):
    return json.dumps({"verdict": v, "note": note})


def design(*answers, ideas=1):
    ask, asked = scripted(*answers)
    approved, log = agent_pair.design(ideas, lab.setups(), ask, "B", "R", TODAY)
    return approved, log, [m for m, _ in asked]


def test_an_approved_idea_gets_the_fixed_cost_and_todays_date():
    approved, _, asked = design(built(proposal()), verdict("APPROVE"))
    setup = approved["quiet_winners"]
    assert setup["cost"] == {"per_side": 0.001} and setup["created"] == TODAY
    assert asked == ["B", "R"]


def test_a_rejected_or_unreadable_review_stops_the_idea():
    assert design(built(proposal()), verdict("REJECT"))[0] == {}
    assert design(built(proposal()), "looks great!")[0] == {}


def test_only_one_revision_is_allowed():
    approved, _, asked = design(
        built(proposal()), verdict("REVISE"), built(proposal("second_try")), verdict("REVISE")
    )
    assert approved == {} and asked == ["B", "R", "B", "R"]


@pytest.mark.parametrize(
    "bad",
    [
        proposal(name="../../evil"),
        proposal(name="trend_both"),
        proposal(coins=500),
        proposal(each_side=True),
        proposal(parts=[{"feature": "__import__", "days": 7, "weight": 1}]),
        proposal(parts=[{"feature": "return", "days": 7, "weight": float("nan")}]),
        proposal(leverage=10),
    ],
)
def test_code_refuses_bad_proposals_before_the_reviewer_sees_them(bad):
    approved, log, asked = design(built(bad), built(bad))
    assert approved == {} and asked == ["B", "B"]
    assert "Refused by code" in log[0]["steps"][0]["note"]


def test_the_same_rule_under_a_new_name_is_refused():
    twin = proposal("other_name")
    twin["rule"]["parts"] = twin["rule"]["parts"][::-1]
    approved, log, _ = design(
        built(proposal(), twin), verdict("APPROVE"), built(twin), ideas=2
    )  # fmt: skip
    assert list(approved) == ["quiet_winners"]
    assert "same rule as quiet_winners" in log[1]["steps"][0]["note"]


def test_more_ideas_than_asked_for_are_dropped():
    approved, _, _ = design(built(proposal(), proposal("extra_one")), verdict("APPROVE"))
    assert list(approved) == ["quiet_winners"]


def test_saved_file_reads_back_as_the_same_setup():
    setup = agent_pair.setup_of(agent_pair.Proposal(**proposal()), TODAY)
    setup["idea"] = 'Quotes " and\nnew = "lines" stay text.'
    back = lab.check("x", tomllib.loads(agent_pair.to_toml(setup)))
    assert back["rule"] == setup["rule"] and back["created"] == TODAY
    assert back["idea"] == 'Quotes " and new = "lines" stay text.'


def test_blend_with_one_return_block_equals_momentum():
    d = market()
    args = [d[k] for k in ("close", "volume", "funding")]
    rule = proposal(parts=[{"feature": "return", "days": 28, "weight": 1}])["rule"]
    momentum = lab.target(lab.setups()["momentum"]["rule"], *args)
    assert lab.target(rule, *args).sort_index().equals(momentum.sort_index())


@pytest.mark.parametrize("name", lab.FEATURES)
def test_every_block_gives_a_value_and_balanced_sides(name):
    d = market()
    args = [d[k] for k in ("close", "volume", "funding")]
    assert np.isfinite(lab.feature(name, 20, *args)).all()
    rule = proposal(parts=[{"feature": name, "days": 20, "weight": -1}])["rule"]
    weights = lab.target(rule, *args)
    assert abs(weights.sum()) < 1e-9 and weights.abs().sum() == pytest.approx(1)


def test_without_a_key_nothing_is_sent(monkeypatch):
    monkeypatch.setattr(
        agent_pair.settings, "llm_api_key", agent_pair.settings.llm_api_key.__class__("")
    )
    monkeypatch.setattr(agent_pair.urllib.request, "urlopen", lambda *a, **k: pytest.fail("sent"))
    with pytest.raises(RuntimeError, match="LLM_API_KEY"):
        agent_pair.ask("m", "s", "u")
