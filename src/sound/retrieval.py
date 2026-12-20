"""Retrieval: the tracks nearest a night, by exact search over vectors. Stub for the failing tests; the code follows."""

from __future__ import annotations

from dataclasses import dataclass


class RetrievalError(ValueError):
    pass


TOP = 300
RRF_K = 60


@dataclass(frozen=True)
class NightTexts:
    unsaid: str
    phrase: str
    feeling: str | None = None
    day: str = ""


class Genes:
    def __init__(self, *args, **kwargs):
        raise NotImplementedError

    def config(self):
        raise NotImplementedError

    @classmethod
    def from_config(cls, config):
        raise NotImplementedError


def build_index(catalogue, embed, index_text):
    raise NotImplementedError


def rrf_scores(lists, size):
    raise NotImplementedError


def keyword_ranked(index, text):
    raise NotImplementedError


def ranked(night, genes, catalogue, embed, *, top=TOP, index=None):
    raise NotImplementedError


def hubness(nights, genes, catalogue, embed, *, top=TOP, share=0.01, index=None):
    raise NotImplementedError
