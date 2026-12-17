"""Re-render an accepted S1 Plate edition with today's typography (owner request, 29 Nov 2026).

The word, the photograph and everything above the gloss stay as published; only the gloss is redrawn.
"""
import base64
import json
from dataclasses import replace
from pathlib import Path
import shutil

from PIL import Image, ImageChops, ImageDraw, ImageStat
import pytest

from scripts import refresh_studio_footer as footer
from src.zeitgeist.plate import edition_look as L
from src.zeitgeist.publication import write_publication_manifest
from src.zeitgeist.visual_router import encode_plate

ROOT = Path(__file__).resolve().parents[1]
WORD, GLOSS, DATE = 'Narthex', 'A quiet vestibule of expectant arrival.', '2026-11-29'
CREDIT = 'Photograph by Fixture'
needs_shaping = pytest.mark.skipif(not L.shaping_available(), reason='raqm not installed here')


def hero():
    image = Image.new('RGB', (1200, 800), (150, 120, 90))
    draw = ImageDraw.Draw(image)
    draw.rectangle([420, 160, 780, 640], fill=(60, 80, 70))
    draw.ellipse([520, 260, 680, 420], fill=(30, 110, 120))
    return image


PLAIN = dict(voice='wide', gloss_face='italic', colour_on=False, device='none', setting='standard')
RULE = dict(voice='wide', gloss_face='italic', colour_on=True, device='rule', setting='standard')


def published_plan(lettering, **kwargs):
    with L.use_lettering(lettering):
        plan = L.plan_night(DATE, [], hero(), word=WORD, gloss=GLOSS, credit=CREDIT, lettering=lettering)
        plan = replace(plan, template='S1_PLATE', placement=None, **(kwargs or PLAIN))
        if lettering == 'v2+rotate':
            plan = L.resolve_plan(plan, hero(), word=WORD, gloss=GLOSS, date_iso=DATE, credit=CREDIT)
    return plan


def heavier_gloss(monkeypatch):
    """Stand-in for the previous typography: the same layout with a heavier gloss face."""
    for spec in L.FONT_SETS.values():
        monkeypatch.setitem(spec, 'gloss', {face: ('corm_i', 700, 50, 1.30) for face in ('italic', 'roman', 'sans')})
    L._font.cache_clear()


def publish(tmp_path, monkeypatch, *, heavier=True, **plan_kwargs):
    monkeypatch.setenv('STATE_STORE_BACKEND', 'json')
    for name in ('assets', 'data', 'config', 'variants'):
        shutil.copytree(ROOT / name, tmp_path / name)
    for name in ('README.md', 'PROJECTS.md'):
        shutil.copy2(ROOT / name, tmp_path / name)
    lettering = footer._switch_lettering(tmp_path)
    entry = dict(schema_version='2.0', date=DATE, word=WORD, gloss=GLOSS, visual_medium='PHOTOGRAPHY',
                 visual_tier_used='PHOTOGRAPHY', curatorial_archetype='S1_PLATE',
                 fallback_webp_path=f'assets/pulse/{DATE}.webp', unsplash_photographer='Fixture',
                 artwork_artist='Fixture', artwork_source='Unsplash',
                 published_at=f'{DATE}T08:54:00Z', updated_at=f'{DATE}T08:54:00Z',
                 mood_votes={'spot_on': 0, 'too_sunny': 0, 'too_heavy': 0})
    hero().save(tmp_path / entry['fallback_webp_path'], format='WEBP', quality=85)
    with monkeypatch.context() as m:
        if heavier:
            heavier_gloss(m)
        plates = L.render_edition_pair(hero(), word=WORD, gloss=GLOSS, date_iso=DATE, credit=CREDIT,
                                       plan=published_plan(lettering, **plan_kwargs))
    L._font.cache_clear()
    for theme, plate in zip(('light', 'dark'), plates):
        (tmp_path / f'assets/daily_pulse_{theme}.webp').write_bytes(encode_plate(plate))
    encoded = base64.b64encode((tmp_path / 'assets/daily_pulse_dark.webp').read_bytes()).decode()
    w, h = plates[1].size
    (tmp_path / 'assets/daily_pulse.svg').write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
        'data-publication-layout="curatorial"><metadata id="mood-votes">{}'
        f'</metadata><image width="{w}" height="{h}" href="data:image/webp;base64,' + encoded + '"/></svg>')
    manifest = write_publication_manifest(tmp_path, date=DATE, word=WORD, gloss=GLOSS,
        archetype='S1_PLATE', medium='PHOTOGRAPHY', archive_path=entry['fallback_webp_path'])
    entry['publication_id'] = manifest['publication_id']
    pulse = {'date': DATE, 'word': WORD, 'gloss': GLOSS, 'visual_medium': 'PHOTOGRAPHY',
             'curatorial_archetype': 'S1_PLATE', 'published_pulse': entry,
             'publication_id': entry['publication_id'], 'state_version': 3,
             'visitor_mood_tally': entry['mood_votes']}
    (tmp_path / 'data/zeitgeist_state.json').write_text(json.dumps(pulse))
    (tmp_path / 'data/pulse_feed.json').write_text(json.dumps({'entries': [entry]}))
    return tmp_path, manifest, plates


@pytest.fixture
def accepted(tmp_path, monkeypatch):
    return publish(tmp_path, monkeypatch)


def _gloss_top(lettering, **kwargs):
    plan = published_plan(lettering, **kwargs)
    with L.use_lettering(plan.lettering):
        ops, _h, _box = L._layout_plate(plan, WORD, GLOSS, DATE, CREDIT)
    first = next(op for op in ops if op[0] == 'text' and op[1] == 'gloss')
    st = first[3]
    return int((first[6] - st.baseline_in_line()) * L.SCALE)


@needs_shaping
def test_only_the_gloss_is_redrawn_and_the_photograph_keeps_its_published_pixels(accepted):
    root, manifest, _ = accepted
    archive = (root / f'assets/pulse/{DATE}.webp').read_bytes()
    old_plates = [Image.open(root / f'assets/daily_pulse_{t}.webp').convert('RGB') for t in ('light', 'dark')]
    corrected = footer.correct_assets(root, manifest['publication_id'])
    assert corrected['publication_id'] != manifest['publication_id']
    assert corrected['archetype'] == 'S1_PLATE' and corrected['word'] == WORD
    assert (root / f'assets/pulse/{DATE}.webp').read_bytes() == archive
    top = _gloss_top(footer._switch_lettering(root))
    for theme, old in zip(('light', 'dark'), old_plates):
        new = Image.open(root / f'assets/daily_pulse_{theme}.webp').convert('RGB')
        assert new.width == old.width
        above = ImageChops.difference(new.crop((0, 0, new.width, top)), old.crop((0, 0, old.width, top)))
        assert max(ImageStat.Stat(above).mean) < 1.0  # word row and photograph as published
        below = ImageChops.difference(new.crop((0, top, new.width, top + 120)), old.crop((0, top, old.width, top + 120)))
        assert max(ImageStat.Stat(below).mean) > 2.0  # the gloss changed
    svg = (root / 'assets/daily_pulse.svg').read_text()
    assert base64.b64encode((root / 'assets/daily_pulse_dark.webp').read_bytes()).decode() in svg
    w, h = Image.open(root / 'assets/daily_pulse_dark.webp').size
    assert f'width="{w}" height="{h}" viewBox="0 0 {w} {h}"' in svg and f'<image width="{w}" height="{h}"' in svg
    assert 'typography' in footer.COMMIT_MESSAGES['S1_PLATE'] and '[skip ci]' in footer.COMMIT_MESSAGES['S1_PLATE']


@needs_shaping
def test_a_plate_whose_word_row_differs_is_refused(accepted):
    root, manifest, old_plates = accepted
    for theme, old in zip(('light', 'dark'), old_plates):
        tampered = old.copy()
        ImageDraw.Draw(tampered).rectangle([900, 1450, 1500, 1520], fill=(200, 30, 30))
        (root / f'assets/daily_pulse_{theme}.webp').write_bytes(encode_plate(tampered))
    manifest = write_publication_manifest(root, date=DATE, word=WORD, gloss=GLOSS,
        archetype='S1_PLATE', medium='PHOTOGRAPHY', archive_path=f'assets/pulse/{DATE}.webp')
    pulse = json.loads((root / 'data/zeitgeist_state.json').read_text())
    pulse['publication_id'] = pulse['published_pulse']['publication_id'] = manifest['publication_id']
    (root / 'data/zeitgeist_state.json').write_text(json.dumps(pulse))
    feed = json.loads((root / 'data/pulse_feed.json').read_text())
    feed['entries'][0]['publication_id'] = manifest['publication_id']
    (root / 'data/pulse_feed.json').write_text(json.dumps(feed))
    with pytest.raises(ValueError, match='published plate'):
        footer.correct_assets(root, manifest['publication_id'])


def test_without_shaped_text_the_re_render_is_refused(accepted, monkeypatch):
    root, manifest, _ = accepted
    monkeypatch.setattr(L, 'shaping_available', lambda: False)
    with pytest.raises(ValueError, match='[Ss]haped'):
        footer.correct_assets(root, manifest['publication_id'])


def test_a_different_publication_id_is_refused(accepted):
    root, _, _ = accepted
    with pytest.raises(ValueError):
        footer.correct_assets(root, '0' * 20)


@pytest.mark.parametrize('archetype', ['S1_FRAME', 'S1_SUBTITLE', 'S1_CAESURA'])
def test_on_photo_editions_are_not_correctable(archetype):
    assert archetype not in footer.CORRECTABLE


@needs_shaping
def test_a_night_with_the_colour_rule_keeps_its_rule(tmp_path, monkeypatch):
    root, manifest, _ = publish(tmp_path, monkeypatch, **RULE)
    old_plates = [Image.open(root / f'assets/daily_pulse_{t}.webp').convert('RGB') for t in ('light', 'dark')]
    footer.correct_assets(root, manifest['publication_id'])
    lettering = footer._switch_lettering(root)
    top = _gloss_top(lettering, **RULE)
    expected = L.render_edition_pair(hero(), word=WORD, gloss=GLOSS, date_iso=DATE, credit=CREDIT,
                                     plan=published_plan(lettering, **RULE))
    for theme, old, want in zip(('light', 'dark'), old_plates, expected):
        new = Image.open(root / f'assets/daily_pulse_{theme}.webp').convert('RGB')
        assert new.size == want.size
        above = ImageChops.difference(new.crop((0, 0, new.width, top)), old.crop((0, 0, old.width, top)))
        assert max(ImageStat.Stat(above).mean) < 1.0


@needs_shaping
def test_a_gloss_already_in_the_current_typography_is_left_alone(tmp_path, monkeypatch):
    root, manifest, _ = publish(tmp_path, monkeypatch, heavier=False)
    with pytest.raises(ValueError, match='already'):
        footer.correct_assets(root, manifest['publication_id'])


def test_a_plate_reduced_by_the_byte_budget_is_refused(accepted):
    root, manifest, old_plates = accepted
    if not L.shaping_available():
        pytest.skip('raqm not installed here')
    for theme, old in zip(('light', 'dark'), old_plates):
        old.resize((1800, round(old.height * 0.75))).save(root / f'assets/daily_pulse_{theme}.webp', format='WEBP')
    manifest = write_publication_manifest(root, date=DATE, word=WORD, gloss=GLOSS,
        archetype='S1_PLATE', medium='PHOTOGRAPHY', archive_path=f'assets/pulse/{DATE}.webp')
    pulse = json.loads((root / 'data/zeitgeist_state.json').read_text())
    pulse['publication_id'] = pulse['published_pulse']['publication_id'] = manifest['publication_id']
    (root / 'data/zeitgeist_state.json').write_text(json.dumps(pulse))
    feed = json.loads((root / 'data/pulse_feed.json').read_text())
    feed['entries'][0]['publication_id'] = manifest['publication_id']
    (root / 'data/pulse_feed.json').write_text(json.dumps(feed))
    with pytest.raises(ValueError, match='byte budget'):
        footer.correct_assets(root, manifest['publication_id'])
