"""What the page's art director may spend in a night, and the way to ask it within that.

The shared spend guard prices, reserves and settles every call, as it does for the edition. The limits here lie on top of it and count in the
director's own records: so much for a call, a night and a month. A night is a date and not a start: when a run was killed, the next one counts its
calls too, and takes the answers that had come instead of paying for them again. A call that would pass a limit isn't sent: ask() raises Stop with
no_money or no_time. The director's test has a budget of its own (scripts/page_director_test.py).
"""
from __future__ import annotations

from decimal import Decimal
import hashlib
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from src.site_publish.composer import Stop
from src.site_publish.director_ask import asker
from src.site_publish.questions import CHOOSING
from src.sound.limits import LimitRefused, NightGuard, month_room
from src.zeitgeist.plate.art_director import _retryable as worth_another_try
from src.zeitgeist.spend_guard import MAX_IMAGE_SIDE, SpendBlocked, guard_genai_client, refused_before_dispatch

KIND = "page_director"
CALL_USD = (Decimal("0.10"),) * 60   # so many questions a night at most, repeats included; most show one page and cost about a cent. The dearest shows the card and two sheets of each of three pages
NIGHT_USD = Decimal("0.50")
MONTH_USD = Decimal("15.50")
CHOICE_USD = Decimal("0.048")  # the most that a question of the choice holds: the two pictures of three pages and an answer of FEW_TOKENS
DEARER = Decimal("1.6")        # it shows four pictures or six, and the usual question two
TOGETHER = 3                  # questions out at once. Each holds its highest price until its receipt is there
MOST_RECORDS = 1000
CALL_SECONDS = 150
PAUSE = 20          # seconds, before a busy provider is asked once more
AGAIN = "\n\nAsked once more: answer only the JSON."


def night_room(store: Any, day: str) -> Decimal:
    """What the month has left for this night. Raises LimitRefused when it is less than a night may cost."""
    room = month_room(store.load_run_records(kind=KIND, limit=MOST_RECORDS), day, MONTH_USD)
    if room < NIGHT_USD:
        raise LimitRefused("month_limit")
    return room


class _Marking:
    """The provider's client, except that sent() is told just before each paid call leaves. When it raises, the call does not leave."""

    def __init__(self, raw: Any, sent: Callable[[], None]) -> None:
        self.models, self._raw, self._sent = self, raw, sent

    def generate_content(self, **request: Any) -> Any:
        self._sent()
        return self._raw.models.generate_content(**request)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._raw.models, name)


class _WithAChoice(NightGuard):
    """The night's limits, and what is kept aside for choosing among the finished pages: a long discussion must not eat the choice. now.step is the step of the
    question that this thread asks, to_choose for how many questions the choice still needs money (ArtDirector.to_choose)."""

    def __init__(self, *given: Any, now: threading.local, to_choose: Callable[[], int], **more: Any) -> None:
        super().__init__(*given, **more)
        self._now, self._to_choose = now, to_choose

    def _hold(self, maximum: Any, spent: Decimal) -> Decimal:
        hold = super()._hold(maximum, spent)
        if self._now.step.partition(" ")[0] != CHOOSING and (many := self._to_choose()):
            usual = min(DEARER * spent / len(self.held), CHOICE_USD) if self.held else CHOICE_USD / 3
            if spent + hold + usual * (many - 1) + CHOICE_USD > self._night_usd:   # its last question needs its highest price free; those before it have their receipts by then
                raise LimitRefused("call_limit")
        return hold


class Purse:
    """ask() of the director for one night, also for several questions at once. record is kept with keep(record) before every call: its holds, which
    questions left, and the answers that came. When it can't be kept, no call leaves. left() is how many seconds the night still has."""

    def __init__(self, guard: Any, raw: Any, record: dict[str, Any], keep: Callable[[Mapping[str, Any]], bool], room: Decimal, left: Callable[[], float] = lambda: float("inf"),
                 pause: Callable[[float], None] = time.sleep, to_choose: Callable[[], int] = lambda: 0) -> None:
        self._record, self._keep, self._left, self._pause = record, keep, left, pause
        self._now, self._one, self._settled, self._out = threading.local(), threading.RLock(), threading.Condition(), 0
        self._came = 0   # answers and failures of questions that did leave
        held, receipts = ([str(usd) for usd in record.get(name) or []] for name in ("held_usd", "so_far_usd"))
        self._earlier = earlier = [*receipts, *held[len(receipts):]]   # of a run that was killed: by its receipts as far as they were kept, the rest by what was held. room has them already
        record |= {"held_usd": earlier, "sent": record.get("sent") or 0, "asked": list(record.get("asked") or []), "said": list(record.get("said") or [])}
        self._kept = list(record["said"])
        self._guard = _WithAChoice(guard, lambda holds: self._save(lambda: {"held_usd": [*earlier, *holds]}), room, call_usd=CALL_USD[len(earlier):],
                                   night_usd=NIGHT_USD - sum(map(Decimal, earlier), Decimal("0")), settles=True, now=self._now, to_choose=to_choose)
        self._ask = asker(guard_genai_client(_Marking(raw, lambda: self._save(lambda: {"sent": record["sent"] + 1, "asked": [*record["asked"], self._now.of]})), self._guard,
                                             request_timeout_seconds=CALL_SECONDS, max_input_image_side=MAX_IMAGE_SIDE))

    def _save(self, fields: Callable[[], dict[str, Any]]) -> None:
        with self._one:
            self._record.update(fields())
            if not self._keep(self._record):
                raise OSError("the record was not kept")

    def _say(self, **answer: str) -> None:
        """Keeps what became of this thread's question, for a run that has to start again. When that fails, this run has it all the same."""
        so_far = [*self._earlier, *map(str, self._guard.costs())]   # before our lock: the guard saves a hold while it has its own
        with self._one:
            self._record["said"].append({"of": self._now.of, **answer})
            self._record["so_far_usd"] = so_far
            self._keep(self._record)

    def _said(self) -> dict[str, str] | None:
        with self._one:
            answer = next((answer for answer in self._kept if answer["of"] == self._now.of), None)
            if answer:
                self._kept.remove(answer)
            return answer

    def ask(self, step: str, question: str, pictures: Sequence[tuple[bytes, str]]) -> str:
        """The text of the answer; an empty one when its thinking took all the room."""
        # the same words about other pictures are another question
        self._now.step = step
        self._now.of = hashlib.sha256(b"".join(hashlib.sha256(part).digest() for part in (step.encode(), question.encode(), *(picture for picture, _ in pictures)))).hexdigest()
        if answer := self._said():   # it came before the run was killed, and is paid for. That nothing could be asked is an answer too, or the same night would come to another page
            if "ended" in answer:
                raise Stop(answer["ended"])
            return answer["text"]
        try:
            text = self._paid(step, question, pictures)
        except Stop as end:
            self._say(ended=end.why)
            raise
        self._say(text=text)
        return text

    def _paid(self, step: str, question: str, pictures: Sequence[tuple[bytes, str]]) -> str:
        tries = 0
        while True:
            with self._settled:
                self._settled.wait_for(lambda: self._out < TOGETHER)
                if self._left() < CALL_SECONDS:
                    raise Stop("no_time")
                self._out, came = self._out + 1, self._came
            refused = False
            try:
                times = self._record["asked"].count(self._now.of)   # in other words: a request that is in the ledger twice looks like one that was paid twice
                return self._ask(step, question + AGAIN * times, pictures)
            except Exception as fault:
                refused = isinstance(fault, SpendBlocked) and refused_before_dispatch(fault) and not worth_another_try(fault)
                if not refused and (tries or not worth_another_try(fault)):
                    raise
            finally:
                with self._settled:
                    self._out -= 1
                    self._came += not refused
                    self._settled.notify_all()
            if refused:
                with self._settled:   # the others hold their highest price. When one of them has its receipt, there may be room
                    self._settled.wait_for(lambda: self._came > came or not self._out, 2 * CALL_SECONDS)
                    if self._came == came:
                        raise Stop("no_money")
                continue
            tries += 1
            self._pause(PAUSE)

    def ended(self) -> dict[str, Any]:
        """What the calls cost by their receipts, those of a killed run by what was held for them, and whether all of this run's settled cleanly."""
        return {"cost_usd": [*self._earlier, *(str(cost) for cost in self._guard.costs())], "clean": self._guard.clean()}
