"""One upload at a time, wherever it runs. GitHub's queue keeps its own page jobs apart; a job in Google Cloud isn't in that queue. So a run first puts
a note into the private bucket, outside the folder of the kept nights: who holds it and until when. Google writes or deletes the note only if it is
still the one that was read, so of two runs one gets it."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from src.site_publish.nightly import Red

NAME = "lock/site-publish"
TRIES, NAP = 5, 3


class Held(Red):
    """Another run is at work on the site."""


class SharedLock:
    """holder: the run's own name, the same in each of its steps. seconds: longer than the run may live."""

    API = "https://storage.googleapis.com"

    def __init__(self, bucket: str, holder: str, seconds: int, token, open_=urllib.request.urlopen, clock=time.time, nap=time.sleep, over=lambda holder: False):
        self.over = over   # says of a run that it has ended for certain, without giving the note back
        self.holder, self.seconds, self.token, self.open, self.clock, self.nap = holder, seconds, token, open_, clock, nap
        self.note = f"/storage/v1/b/{bucket}/o/{urllib.parse.quote(NAME, safe='')}"
        self.made = f"/upload/storage/v1/b/{bucket}/o?uploadType=media&name={urllib.parse.quote(NAME, safe='')}&ifGenerationMatch="
        self.generation = None

    def _call(self, method: str, address: str, data: bytes | None = None) -> bytes:
        request = urllib.request.Request(self.API + address, data=data, method=method,
                                         headers={"Authorization": "Bearer " + self.token(), "Content-Type": "application/json"})
        with self.open(request, timeout=30) as answer:
            return answer.read()

    def _write(self, over: str) -> None:
        text = json.dumps({"holder": self.holder, "until": self.clock() + self.seconds}).encode()
        self.generation = json.loads(self._call("POST", self.made + over, text))["generation"]

    def _look(self) -> None:
        """At a note that is there: ours, another run's, or ended and ours to replace."""
        generation = json.loads(self._call("GET", self.note))["generation"]
        text = self._call("GET", f"{self.note}?alt=media&generation={generation}")
        try:
            held = json.loads(text)
            holder, until = held["holder"], float(held["until"])
        except (ValueError, KeyError, TypeError):
            raise Red("the lock cannot be read: a person looks first") from None
        if until <= self.clock() or self.over(holder):
            self._write(generation)
        elif holder == self.holder:   # an earlier step of this run, or a write of ours whose answer was lost
            self.generation = generation
        else:
            raise Held("another run holds the lock")

    def take(self) -> None:
        """Red when another run holds it, or when Google does not say."""
        for _ in range(TRIES):
            try:
                try:
                    return self._write("0")
                except urllib.error.HTTPError as there:
                    if there.code != 412:
                        raise
                return self._look()
            except urllib.error.HTTPError as fault:
                if fault.code not in (404, 412, 429) and fault.code < 500:
                    raise Red(f"the lock could not be asked for: Google answers {fault.code}") from None
            except OSError:
                pass
            self.nap(NAP)
        raise Red("the lock could not be asked for: no answer from Google")

    def release(self) -> None:
        if self.generation is None:
            return
        try:
            self._call("DELETE", f"{self.note}?ifGenerationMatch={self.generation}")
        except OSError as fault:   # 404 and 412: it had ended, and another run has it
            if getattr(fault, "code", None) not in (404, 412):
                print("the lock was not given back; it ends by itself")
        self.generation = None
