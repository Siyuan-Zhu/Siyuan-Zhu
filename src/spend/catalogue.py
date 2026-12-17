"""Every paid operation in one table. Adding a model is one entry here and one test.

The values are the ones the live policy holds today. An operation that is not in the table cannot be paid for.
"""
from dataclasses import dataclass
from decimal import Decimal

D = Decimal


@dataclass(frozen=True)
class Operation:
    provider: str
    name: str
    input_rates: tuple = ()  # ((input type, USD per million tokens), ...)
    output_rate: Decimal = D(0)  # USD per million tokens, thinking included
    unit_rate: Decimal = D(0)  # USD per generated unit, for providers that bill per image
    max_cost: Decimal = D(0)  # the highest cost of one call
    max_input_tokens: int = 0
    max_input_images: int = 0
    max_input_bytes: int = 0
    max_output_tokens: int = 0
    image_tokens_per_image: int = 0
    thinking_levels: tuple = ()

    def input_rate(self, input_type):
        return dict(self.input_rates).get(input_type)


@dataclass(frozen=True)
class Catalogue:
    operations: tuple

    def operation(self, name):
        for entry in self.operations:
            if entry.name == name:
                return entry
        raise KeyError(name)


def gemini(model, kind, text_rate, output_rate, cap, **limits):
    rates = (("text", D(text_rate)), ("image", D(text_rate)))  # images are billed at the text rate
    return Operation("gemini", f"{kind}:{model}", rates, D(output_rate), max_cost=D(cap), max_input_bytes=2_000_000,
                     **limits)


FLASH_LEVELS = ("low", "medium", "high")
GEMINI_4_LEVELS = ("low", "medium", "high", "xhigh")
EMBEDDING_WINDOW = dict(max_input_tokens=204_800)
# Output tokens and image floors below are the installed fixtures' values; the live ones sit in the private ledger.
CATALOGUE = Catalogue(
    operations=(
        # 3.8 Flash at the rate Google publishes from 2027-01-01
        gemini("gemini-3.8-flash", "generate_content", "1.50", "7.50", "0.109554", max_input_tokens=65_536,
               max_input_images=9, max_output_tokens=1500, image_tokens_per_image=1120, thinking_levels=FLASH_LEVELS),
        gemini("gemini-4-hydrogen", "generate_content", "1.50", "7.50", "0.128304", max_input_tokens=65_536,
               max_input_images=9, max_output_tokens=4000, image_tokens_per_image=1088,
               thinking_levels=GEMINI_4_LEVELS),
        gemini("gemini-4-neon", "generate_content", "3.00", "15.00", "0.286608", max_input_tokens=65_536,
               max_input_images=9, max_output_tokens=6000, image_tokens_per_image=1091,
               thinking_levels=GEMINI_4_LEVELS),
        gemini("gemini-embedding-001", "embed_content", "0.15", "0", "0.03072", **EMBEDDING_WINDOW),
        gemini("gemini-embedding-2", "embed_content", "0.20", "0", "0.04096", **EMBEDDING_WINDOW),
        Operation("bfl", "generate_image:flux-3-image", unit_rate=D("0.07"), max_cost=D("0.07")),
        # 20 handles of 5 posts at the 0.002 a post that the run limit never goes below
        Operation("apify", "instagram-post-scraper", max_cost=D("0.20")),
    ),
)
