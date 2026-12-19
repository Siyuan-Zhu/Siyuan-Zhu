"""With ZEITGEIST_KEEP_LOOK=1 the night's private record and archive keep why the edition looks as it does."""
import json
from io import BytesIO

import pytest

from src.zeitgeist import evidence_archive, run_record
from src.zeitgeist import visual_router as VR
from src.zeitgeist.plate import art_director as AD
from tests.test_art_director import CREDIT, DAY, GLOSS, THESIS, WORD, _brief, _cmp, _happy, _photo, _Resp, _run
from tests.test_evidence_archive import META_ID, _ArchiveStore, _seed_cache
from tests.test_run_record_wiring import _edition_setup

SWITCH = "ZEITGEIST_KEEP_LOOK"


def test_the_reading_the_comparisons_and_the_pick_are_kept():
    required, a, b, short, script = _happy()
    kept = {}
    _run(script, kept=kept)
    assert required in kept["offered"] and set(short) <= set(kept["offered"]) and kept["required"] == required
    assert kept["brief"] == {"strengths": ["single_subject"], "weaknesses": ["flat_light"], "register": "plain",
                             "shortlist": short}
    first, second = kept["comparisons"]
    assert first["order"] == short and second["order"] == short[::-1] and first["pick"] == second["pick"] == a
    assert first["plates"][a] == {"weakest": "stiff_or_formal", "answers": "single_subject"}
    assert first["plates"][b]["answers"] == "flat_light"
    assert kept["verdict"] == "ok"
    assert kept["chosen"] == {"model": "test-model", "calls": 4, "fallback": 0, "pick": a, "reason": "none"}


def test_a_flaw_and_the_runner_up_are_kept():
    _, a, b, short, script = _happy()
    script[-1] = {"verdict": "crowded"}
    kept = {}
    _run(script, kept=kept)
    assert kept["verdict"] == "crowded" and kept["comparisons"][0]["pick"] == a and kept["chosen"]["pick"] == b


def test_what_was_reached_stays_when_rotation_decides():
    _, a, b, short, script = _happy()
    script[2] = _cmp(short[::-1], b, runner=a)
    kept = {}
    assert _run(script, kept=kept)[0] is None
    assert [c["pick"] for c in kept["comparisons"]] == [a, b] and "verdict" not in kept
    assert kept["chosen"]["pick"] == "rotation" and kept["chosen"]["reason"] == "disagree"


def test_no_free_text_is_kept():
    _, a, b, short, script = _happy()
    script[0] = {**script[0], "note": "free text of a model"}
    script[-1] = {"verdict": "free text of a model"}
    kept = {}
    _run(script, kept=kept)
    text = json.dumps(kept)
    assert "free text" not in text and GLOSS not in text and THESIS not in text and "verdict" not in kept


def test_keeping_changes_neither_the_calls_nor_the_plan():
    plain, client = _run(_happy()[-1])
    kept_plan, kept_client = _run(_happy()[-1], kept={})
    assert plain == kept_plan and plain.placement == kept_plan.placement
    assert [c["contents"][-1] for c in client.calls] == [c["contents"][-1] for c in kept_client.calls]


class _Broken(dict):
    def __setitem__(self, key, value):
        raise RuntimeError("cannot keep")

    update = setdefault = __setitem__


def test_a_fault_in_keeping_leaves_the_choice_as_it_was():
    plan, client = _run(_happy()[-1], kept=_Broken())
    assert plan == _run(_happy()[-1])[0] and len(client.calls) == 4


@pytest.mark.parametrize("director", [True, False])
def test_what_was_drawn_is_kept_with_the_one_who_chose_it(monkeypatch, director):
    _, a, b, short, script = _happy()
    plan = _run(script)[0]
    monkeypatch.setattr(AD, "direct_night", lambda *args, kept=None, **kw: plan if director else None)
    look = {}
    args = dict(word=WORD, gloss=GLOSS, date_iso=DAY, history=[], credit=CREDIT, director=True, thesis=THESIS)
    template, light, dark = VR._render_edition_look(_photo(), look=look, **args)
    assert look["drawn"]["by"] == ("art_director" if director else "rotation")
    assert look["drawn"]["template"] == template
    assert set(look["drawn"]) == {"by", "template", "voice", "gloss_face", "setting", "lettering", "colour_on", "device", "centred"}
    assert VR._render_edition_look(_photo(), **args) == (template, light, dark)


def test_the_weak_points_belong_to_their_plates_in_both_orders():
    _, a, b, short, script = _happy()
    script[2]["plates"]["A"]["weakest"] = "crowded_edge" if "crowded_edge" in AD.PLATE_WEAKEST else AD.PLATE_WEAKEST[0]
    script[1]["plates"]["A"]["note"] = script[2]["plates"]["B"]["note"] = "free text of a model"
    kept = {}
    _run(script, kept=kept)
    first, second = kept["comparisons"]
    assert second["plates"][short[-1]]["weakest"] == script[2]["plates"]["A"]["weakest"] != "stiff_or_formal"
    assert first["plates"][short[-1]]["weakest"] == second["plates"][short[0]]["weakest"] == "stiff_or_formal"
    assert "free text" not in json.dumps(kept)


@pytest.mark.parametrize("pick, comparisons", [("neither", 2), ("BC", 1), ("", 1), ("Z", 1)])
def test_only_a_pick_that_was_made_is_kept(pick, comparisons):
    script = _happy()[-1]
    script[2]["pick"] = pick
    kept = {}
    assert _run(script, kept=kept)[0] is None
    assert len(kept["comparisons"]) == comparisons and (comparisons == 1 or kept["comparisons"][1]["pick"] == "neither")


def test_a_plan_that_cannot_be_drawn_is_not_named_as_drawn(monkeypatch):
    plan = _run(_happy()[-1])[0]
    monkeypatch.setattr(AD, "direct_night", lambda *args, kept=None, **kw: plan)
    real = VR.encode_plate
    calls = []

    def first_fails(plate):
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("cannot encode")
        return real(plate)

    monkeypatch.setattr(VR, "encode_plate", first_fails)
    look = {}
    VR._render_edition_look(_photo(), word=WORD, gloss=GLOSS, date_iso=DAY, history=[], credit=CREDIT, director=True,
                            thesis=THESIS, look=look)
    assert look["drawn"]["by"] == "rotation"


@pytest.mark.parametrize("director", [True, False])
def test_a_fault_in_keeping_costs_no_plate(monkeypatch, director):
    plan = _run(_happy()[-1])[0]
    monkeypatch.setattr(AD, "direct_night", lambda *args, kept=None, **kw: plan if director else None)
    args = dict(word=WORD, gloss=GLOSS, date_iso=DAY, history=[], credit=CREDIT, director=True, thesis=THESIS)
    plates = VR._render_edition_look(_photo(), **args)
    assert plates is not None and VR._render_edition_look(_photo(), look=_Broken(), **args) == plates


def _directed(monkeypatch):
    """The S1 look with the art director, whose model answers from a script about the options it is offered."""
    real, build, seen, calls = AD.direct_night, AD.build_options, {}, []

    def options(*args, **kw):
        seen["options"] = build(*args, **kw)
        return seen["options"]

    class Client:
        def generate_content(self, *, model, contents, config=None):
            offered, required = seen["options"]
            by_template = {}
            for option in sorted(offered, key=lambda o: o.id != required):
                by_template.setdefault(option.template, option.id)
            short = list(by_template.values())[:3]
            calls.append([part for part in contents if isinstance(part, str)])
            return _Resp(json.dumps([_brief(short), _cmp(short, short[1], runner=short[2]), _cmp(short[::-1], short[1]),
                                     {"verdict": "ok"}][(len(calls) - 1) % 4]))

    client = Client()
    client.models = client
    monkeypatch.setattr(AD, "build_options", options)
    monkeypatch.setattr(AD, "direct_night", lambda *args, **kw: real(*args, **{**kw, "client_factory": lambda: client}))
    monkeypatch.setattr(VR, "edition_look_enabled", lambda root: True)
    monkeypatch.setattr(VR, "edition_look_director_enabled", lambda root: True)
    _a_photo_night(monkeypatch)
    return calls


def _a_photo_night(monkeypatch):
    """One accepted photograph, as the judge would give it; nothing leaves the process."""
    from src.zeitgeist import adk_pipeline as pipeline
    from tests.test_private_run import _photo as _row, _photo_world

    _photo_world(monkeypatch)
    monkeypatch.setattr(VR, "_ping_unsplash_download_location", lambda *a, **k: True)
    monkeypatch.setenv("ZEITGEIST_LIVE_UNSPLASH", "1")
    monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "synthetic-key")
    data = BytesIO()
    _photo().convert("RGB").save(data, "JPEG", quality=92)
    real = pipeline.select_and_render_pulse_assets

    def render(**kw):
        row = VR._candidate_from_unsplash(_row("q1"), data.getvalue())
        row.update(semantic_alignment=0.95, compositional_clarity=0.95, editorial_memorability=0.95, safety_pass=True,
                   _vision_verified=True)
        return real(**{**kw, "candidates": [row], "offline_demo": False})

    monkeypatch.setattr(pipeline, "select_and_render_pulse_assets", render)


def _files(root):
    return {p.name: p.read_bytes() for p in sorted((root / "assets").glob("daily_pulse_*.webp"))}


def test_a_whole_night_is_the_same_and_keeps_the_choice(tmp_path, monkeypatch):
    calls = _directed(monkeypatch)
    off, meta_off, word_off = _night(tmp_path / "off", monkeypatch, "0", None)
    asked, calls[:] = list(calls), []
    on, meta_on, word_on = _night(tmp_path / "on", monkeypatch, "1", None)
    assert asked == calls and len(calls) == 4 and word_off == word_on
    assert _files(tmp_path / "off") == _files(tmp_path / "on") != {}
    assert "look" not in off and "look" not in meta_off
    look = on["look"]
    assert meta_on["look"] == look and look["drawn"]["by"] == "art_director" and look["verdict"] == "ok"
    assert len(look["comparisons"]) == 2 and look["brief"]["register"] == "plain"
    assert look["chosen"]["pick"].split(".")[0] in look["drawn"]["template"].lower()


def test_a_fault_in_keeping_costs_no_night_with_the_older_look(tmp_path, monkeypatch):
    from src.zeitgeist import adk_pipeline as pipeline

    real = pipeline.select_and_render_pulse_assets
    monkeypatch.setattr(pipeline, "select_and_render_pulse_assets",
                        lambda **kw: real(**{**kw, **({"look_out": _Broken()} if "look_out" in kw else {})}))
    plain = _night(tmp_path / "off", monkeypatch, "0")[2]
    assert _night(tmp_path / "on", monkeypatch, "1")[2] == plain
    assert _files(tmp_path / "off") == _files(tmp_path / "on") != {}


def _night(tmp_path, monkeypatch, value, medium="blueprint", offline=True):
    from src.zeitgeist import adk_pipeline as pipeline

    _, events = _edition_setup(tmp_path, monkeypatch, switch="1")
    monkeypatch.setenv(evidence_archive.SWITCH_ENV, "1")
    monkeypatch.delenv(SWITCH, raising=False) if value is None else monkeypatch.setenv(SWITCH, value)
    records = []
    monkeypatch.setattr(run_record, "write_run_record", lambda store, run_id, record: records.append(record) or True)
    store = _ArchiveStore(tmp_path, events)
    _seed_cache(store)
    analysis, _, _ = pipeline.ZeitgeistADKOrchestrator(tmp_path, state_store=store).run(
        "2026-11-21", medium, offline_demo=offline, now_epoch=None if offline else 1795262400.0)  # noon of that day
    return records[0], store.archive[META_ID], analysis.word_of_the_day


def test_the_record_and_the_archive_of_the_night_hold_the_look(tmp_path, monkeypatch):
    record, meta, _ = _night(tmp_path, monkeypatch, "1")
    assert record["look"] == meta["look"] == {"drawn": {"by": "older_look", "template": "CONCRETE_POETRY"}}


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_off_no_key_is_new(tmp_path, monkeypatch, value):
    record, meta, word = _night(tmp_path, monkeypatch, value)
    assert "look" not in record and "look" not in meta and word


def test_a_second_drawing_of_the_night_keeps_nothing_of_the_first(tmp_path, monkeypatch):
    """The photo recovery may draw twice: the record tells only of the plate that went out."""
    import sys
    import types

    from src.zeitgeist import adk_pipeline as pipeline, photo_recovery, spend_guard

    fake = types.ModuleType("google.genai")
    fake.Client = lambda **kw: object()
    google = sys.modules.get("google") or types.ModuleType("google")
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.genai", fake)
    monkeypatch.setattr(google, "genai", fake, raising=False)
    monkeypatch.setattr(spend_guard, "guard_genai_client", lambda client, **kw: client)
    monkeypatch.setenv("GEMINI_API_KEY", "synthetic-key")
    monkeypatch.setenv("ZEITGEIST_LIVE_LLM", "1")
    monkeypatch.setattr(pipeline, "commission_daily_zeitgeist", lambda clusters, **kw: pipeline.DirectorCommission(
        word="Loom", gloss="steady weaving", commissioned_thesis="Looms keep time.",
        selected_cluster_id=clusters[0].cluster_id))
    real, found, collect = pipeline.select_and_render_pulse_assets, [], pipeline.collect_96h_signals
    monkeypatch.setattr(pipeline, "collect_96h_signals", lambda *a, **kw: collect(*a, **{**kw, "offline_demo": True}))

    def render(**kw):
        found.append(dict(kw["look_out"]))
        if len(found) == 1:
            kw["look_out"]["brief"] = {"register": "of the first drawing"}
        return real(**{**kw, "offline_demo": True, "strict_photo_errors": False})

    def twice(first, *, render, **kw):
        render(first)
        return first, render(first), {"recovered": True}

    monkeypatch.setattr(pipeline, "select_and_render_pulse_assets", render)
    monkeypatch.setattr(photo_recovery, "recover_visual", twice)
    record, meta, word = _night(tmp_path, monkeypatch, "1", None, offline=False)
    assert word == "Loom" and found == [{}, {}]
    assert "brief" not in record["look"] and record["look"] == meta["look"] and "drawn" in record["look"]


def test_the_record_names_the_switch():
    assert SWITCH in run_record.SWITCH_NAMES