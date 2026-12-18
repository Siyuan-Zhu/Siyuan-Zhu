"""Bounded editorial recovery; photographs first and guarded AI exceptions."""
import logging
from .visual_router import PhotoSelectionUnavailable

logger = logging.getLogger(__name__)

from .media_provenance import PHOTO_MEDIA, exception_allowed


def ai_exception_allowed(history):
    """Compatibility name for the shared non-photo/uncertainty allowance."""
    return exception_allowed(history)


class RewriteRefused(Exception):
    """A rewrite was refused for copying a source twice; the text from before it stays."""


def recover_visual(commission, *, render, revise, history, photo_required=False):
    """Initial search, one revised search, one same-story word revision; then eligible AI.

    Only an explicit no-photo verdict permits recovery. Provider authorization,
    budget, storage, decoding and publication failures propagate without replay.
    """
    current = commission
    trace = []
    for phase in ('initial_photo','requery_photo','reword_photo'):
        if phase != 'initial_photo':
            try:
                current = revise(current, change_word=phase=='reword_photo')
            except RewriteRefused:
                trace.append({'phase':phase,'status':'rewrite_refused'})
                logger.warning('Photo recovery phase=%s status=rewrite_refused', phase)
                continue
        try:
            result = render(current, photo_only=True)
            trace.append({'phase':phase,'status':'accepted'})
            return current, result, trace
        except PhotoSelectionUnavailable:
            trace.append({'phase':phase,'status':'no_qualifying_photo'})
            logger.warning('Photo recovery phase=%s status=no_qualifying_photo', phase)
    if not photo_required and ai_exception_allowed(history):
        result = render(current, photo_only=False)
        trace.append({'phase':'bounded_visual_exception','status':'accepted'})
        return current, result, trace
    logger.warning('Photo recovery exhausted: photo_required=%s ai_exception_allowed=%s history_count=%d',
                   photo_required, ai_exception_allowed(history), len(history))
    raise PhotoSelectionUnavailable('Bounded photography and same-story revision attempts exhausted; no new publication')


def revision_owner_constraints(owner, current, *, change_word):
    """Preserve owner locks; normalize model text only for the plain-text note seam."""
    constraints = dict(owner)
    note = (str(owner.get('personal_note') or '') + " Keep the same factual story. "
            + ("Choose a subtler word and matching gloss. " if change_word else "Keep word and gloss; broaden concrete photo queries. ")
            + "Original thesis: " + current.commissioned_thesis + ". Previous queries: " + ", ".join(current.unsplash_queries))
    note = ''.join(ch if ord(ch)>=32 and ord(ch)!=127 else ' ' for ch in note)
    note = ' '.join(note.replace('"', "'").replace('<','(').replace('>',')').split())[:950]
    constraints.update(enabled=True, personal_note=note)
    if not change_word:
        constraints.setdefault('override_word', current.word)
        constraints.setdefault('override_phrase', current.gloss)
        # Normalized absent owner fields are None, not missing keys.
        constraints['override_word'] = constraints.get('override_word') or current.word
        constraints['override_phrase'] = constraints.get('override_phrase') or current.gloss
    return constraints
