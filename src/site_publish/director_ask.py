"""The one call behind each question of the art director: Gemini, through the spend guard, with pictures and a question in and a text out."""
from __future__ import annotations

import io
from typing import Any, Callable, Sequence

from PIL import Image, ImageOps

MODEL = "gemini-4-hydrogen"   # the edition's own Director. The smaller model's answers may not be long enough for the second question.
MOST_TOKENS = 6000            # of an answer, its thinking included; the policy allows no more
FEW_TOKENS = 2000             # for a fresh eye and for a choice between pages: a short answer. The guard holds the highest price of a question until its receipt is there
SHORT = ("eye", "second", "same", "match", "first", "held", "choose")   # the first word of these steps

MOST_SIDE = 1600              # pixels; for guard_genai_client(max_input_image_side=...)
MOST_BYTES = 180_000          # of a picture: eight of them and the longest question stay under the 2 MB that the guard lets one call weigh


def fitted(data: bytes, mime: str) -> tuple[bytes, str]:
    """The picture as it is when it is small and light enough, else a JPEG that is: packed harder first, then smaller. Its shape stays, so places in shares
    stay true."""
    with Image.open(io.BytesIO(data)) as opened:
        if max(opened.size) <= MOST_SIDE and len(data) <= MOST_BYTES:
            return data, mime
        picture = ImageOps.exif_transpose(opened).convert("RGB")
    picture.thumbnail((MOST_SIDE, MOST_SIDE), Image.Resampling.LANCZOS)
    for share in (1, .8, .64, .5, .4, .25):
        small = picture.resize((round(picture.width * share), round(picture.height * share)), Image.Resampling.LANCZOS) if share < 1 else picture
        for quality in (80, 65):
            packed = io.BytesIO()
            small.save(packed, "JPEG", quality=quality)
            if packed.tell() <= MOST_BYTES:
                return packed.getvalue(), "image/jpeg"
    raise ValueError("a picture that can not be made light enough")


def asker(client: Any, model: str = MODEL) -> Callable[[str, str, Sequence[tuple[bytes, str]]], str]:
    """ask() for director.choose. client is the guarded one (spend_guard.guard_genai_client); its refusals are passed on."""
    def ask(step: str, question: str, pictures: Sequence[tuple[bytes, str]]) -> str:
        from google.genai import types
        reply = client.models.generate_content(model=model, contents=[*(types.Part.from_bytes(data=data, mime_type=mime) for data, mime in (fitted(*picture) for picture in pictures)), question],
                                               config={"response_mime_type": "application/json", "max_output_tokens": FEW_TOKENS if step.partition(" ")[0] in SHORT else MOST_TOKENS})
        return getattr(reply, "text", None) or ""   # a reply that used all its room for thinking has none; choose() asks once more
    return ask
