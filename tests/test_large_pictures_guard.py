"""Pictures of more than 384 pixels: only for a client that asks for them, on one model, and reserved as two each."""
import io
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from google.genai import types
from PIL import Image
import pytest

from scripts.compare_notice import Budget, CappedGuard
from src.zeitgeist.spend_guard import HYDROGEN_MODEL, HYDROGEN_OPERATION, NEON_MODEL, SpendBlocked, guard_genai_client, refused_before_dispatch
from tests.test_sound_night_guard import answer, real_guard


def raster(*size):
    data = io.BytesIO()
    Image.new("RGB", size, (90, 60, 40)).save(data, "JPEG")
    return types.Part.from_bytes(data=data.getvalue(), mime_type="image/jpeg")


def asked(side, *pictures, model=HYDROGEN_MODEL, guard=None, counted=100, billed=700):
    """What one call reserved in the ledger, and how often it was sent."""
    guard, sent = guard or real_guard(), []
    raw = SimpleNamespace(models=SimpleNamespace(count_tokens=lambda **_: SimpleNamespace(total_tokens=counted),
                                                 generate_content=lambda **request: sent.append(request) or answer({}, billed)))
    more = {} if side is None else {"max_input_image_side": side}
    try:
        guard_genai_client(raw, guard, request_timeout_seconds=60, **more).models.generate_content(
            model=model, contents=[*pictures, "Which?"], config={"response_mime_type": "application/json", "max_output_tokens": 4000})
    except SpendBlocked as refused:
        assert refused_before_dispatch(refused) and not sent
        return str(refused), guard
    held = guard.ledger.mutate(lambda document: list(document["reservations"].values())[-1])
    return Decimal(held["max_gross_usd"]), guard


def price(tokens):
    return (Decimal(tokens) * Decimal("1.50") + 4000 * Decimal("7.50")) / 10 ** 6


def per_picture():
    return real_guard().ledger.mutate(lambda document: document["providers"]["gemini"]["request_limits"][HYDROGEN_OPERATION]["image_tokens_per_image"])


def test_without_the_permission_the_most_is_384_as_before():
    assert asked(None, raster(384, 200))[0] == price(100 + per_picture() + 256)
    assert asked(None, raster(385, 200))[0] == "Inline vision input must be a single raster <=384px"


def test_with_it_a_large_picture_is_reserved_as_two_and_a_small_one_as_one():
    assert asked(1600, raster(1600, 750), raster(384, 200))[0] == price(100 + 3 * per_picture() + 256)
    assert asked(1600, raster(1601, 750))[0] == "Inline vision input must be a single raster <=1600px"


def test_what_the_provider_counts_is_the_least_that_is_reserved():
    assert asked(1600, raster(1600, 750), counted=9000, billed=9000)[0] == price(9000 + 2 * per_picture() + 256)


@pytest.mark.parametrize("side, model", [(1601, HYDROGEN_MODEL), (384, HYDROGEN_MODEL), (True, HYDROGEN_MODEL), ("1600", HYDROGEN_MODEL), (1600, NEON_MODEL)])
def test_the_permission_has_a_limit_and_is_for_one_model_only(side, model):
    assert asked(side, raster(300, 200), model=model)[0] == "Larger pictures are for Gemini 4 Hydrogen only, up to 1600px"


def test_a_program_that_asks_for_it_is_named_here():
    root = Path(__file__).resolve().parents[1]
    users = {path.relative_to(root).as_posix() for folder in ("src", "scripts", "tools") for path in (root / folder).rglob("*.py") if "max_input_image_side" in path.read_text("utf-8")}
    assert users == {"src/zeitgeist/spend_guard.py", "src/site_publish/director_ask.py", "src/site_publish/director_purse.py", "scripts/page_director_test.py"}


def test_a_guard_with_a_cap_of_its_own_passes_it_on():
    budget = Budget(Decimal("5"))
    held, _ = asked(1600, raster(1600, 750), guard=CappedGuard(real_guard(), budget))
    assert held == price(100 + 2 * per_picture() + 256) and budget.calls == 1
    assert asked(None, raster(1600, 750), guard=CappedGuard(real_guard(), budget))[0] == "Inline vision input must be a single raster <=384px"


def test_a_picture_that_costs_up_to_the_reservation_freezes_nothing():
    _, guard = asked(1600, raster(1600, 750), billed=100 + 2 * per_picture())
    assert not guard.ledger.mutate(lambda document: document.get("reconciliation_required"))
    assert json.dumps(guard.snapshot())
