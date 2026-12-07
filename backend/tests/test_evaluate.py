import httpx

from app import evaluate
from app.evaluate import EvalPrompt, judge, load_prompts, score

PROMPT = EvalPrompt(text="p", kind="mood", genres=["dream pop"], artists=["Grouper", "Beach House"],
                    avoid_genres=["death metal"])


def row(artist, genres, title="t"):
    return {"artist": artist, "genres": genres, "title": title}


def test_score_computes_the_rule_based_metrics_and_the_judge_mean():
    rows = [row("Grouper", ["dream pop"]), row("Grouper", ["dream pop"]), row("Gojira", ["death metal"]),
            row("Low", ["slowcore"])]
    result = score(PROMPT, rows, {"Grouper": 2, "Gojira": 0, "Low": 1})
    assert result == {"tracks": 4, "artists": 3, "genre_fit": 0.5, "artist_recall": 0.5, "avoided": 0.25,
                      "judge": 1.25}


def test_score_leaves_undefined_metrics_empty():
    result = score(EvalPrompt(text="p", kind="vague"), [row("Low", ["slowcore"])])
    assert result["genre_fit"] is None and result["artist_recall"] is None and result["judge"] is None


def test_judge_asks_only_about_unrated_artists_and_clamps_scores(monkeypatch):
    asked = []

    def fake_generate(client, body, model):
        asked.append(body["contents"][0]["parts"][0]["text"])
        return [{"id": 0, "score": 5}, {"id": 7, "score": 1}]

    monkeypatch.setattr(evaluate, "generate_json", fake_generate)
    cache = {"m|v1|p": {"Grouper": 2}}
    monkeypatch.setattr(evaluate, "JUDGE_VERSION", "v1")
    ratings = judge(httpx.Client(), "p", [[row("Grouper", []), row("Low", ["slowcore"])]], cache, "m")
    assert ratings == {"Grouper": 2, "Low": 2}
    assert "Low" in asked[0] and "Grouper" not in asked[0]


def test_the_prompt_set_loads_with_known_kinds():
    prompts = load_prompts()
    assert len(prompts) >= 40 and len({p.text for p in prompts}) == len(prompts)
    assert {p.kind for p in prompts} == {
        "genre-era", "like-artist", "mood", "activity", "language-region", "instruments-vocals", "mixed", "vague",
    }
