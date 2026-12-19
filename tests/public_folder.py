"""A folder in the place of the public branch, for tests of the night: what the step writes lands in the folder, and each push is noted."""
from __future__ import annotations

from src.sound import public_state
from src.zeitgeist import listen_handover


class FolderBranch(public_state.Branch):
    def __init__(self, root, pushes, answers=None, before=None):
        super().__init__(root, None, lambda: 60.0)
        self.pushes, self.answers, self.before = pushes, answers, before

    def fetch(self, *paths):
        self._read.clear()
        held = [path.relative_to(self.root).as_posix() for path in (self.root / public_state.FOLDER).glob("*") if path.is_file()]
        self.blobs = {path: path for path in (*held, *public_state.PIECE_FILES, *paths) if (self.root / path).is_file()}

    def git(self, *args, **kwargs):
        assert args[:2] == ("cat-file", "blob"), args
        return (self.root / args[2]).read_bytes()

    def push(self, edits, message, last_look):
        assert all(public_state._ours(path) for path in edits)
        last_look()
        if self.before:
            self.before(sorted(edits))
        self.pushes.append(sorted(edits))
        if self.answers is not None and not self.answers.pop(0):
            raise public_state.Trouble("push_failed")
        public_state._lay(self.root, edits)
        for path, content in edits.items():
            if content is None:
                (self.root / path).unlink()


def on_folder(monkeypatch, store, root, answers=None, before=None):
    """The step for this store and folder, and the list of its pushes: each the sorted paths that it changed.

    answers says for each push whether the branch takes it (all of them when left out); before is called with the paths of each."""
    pushes = []
    monkeypatch.setattr(public_state, "Branch", lambda _root, _run, _left: FolderBranch(root, pushes, answers, before))
    return (lambda: public_state.make_right(root, store, music=True, pages=listen_handover.enabled())), pushes
