"""Check that test stand-ins still reach the code they replace.

A monkeypatch on module.name only changes behaviour while code looks that name up
in that module when it runs. After a function moves, the old module can keep the
name as a bare import: the patch succeeds, changes nothing, and the test can
still pass. Source files are parsed, never imported, because some scripts act
on import.
"""
import ast
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)

# Patches whose module never looks the name up today, each with the reason.
# The check fails on such a patch missing from this list, and on a listed one
# that now reaches code or is gone.
KNOWN_DEAD = {
    ("scripts.reconcile_apify_hold_20261102", "httpx.Client"):
        "the reads moved to scripts.apify_hold_reconcile; the patch still works only "
        "because it changes the shared httpx module",
    ("src.zeitgeist.gemini_tariff", "time.sleep"):
        "the module never calls time.sleep; the patch still works only because it "
        "changes the shared time module that public_tariff_http uses for its retries",
    ("scripts.settle_unanswered_holds", "validate_policy"):
        "a guard that must never run: the module has no such name, so with raising=False "
        "it bites only if the module later imports validate_policy",
    ("src.zeitgeist.adk_pipeline", "route_and_render_visual"):
        "a guard that must never run: imported but not called here, so it bites only on "
        "a call through this module, not on one through visual_router",
    ("src.zeitgeist.curatorial_compositor", "render_curatorial_plates"):
        "a guard that must never run: nothing calls it today, so it bites only on a call "
        "through this module; render_curatorial_plate_pair, patched beside it, is read "
        "when visual_router runs",
}


def read_tree(*dirs):
    """Map each module name under the folders to (source, is_package)."""
    out = {}
    for d in dirs:
        for path in sorted((ROOT / d).rglob("*.py")):
            parts = list(path.relative_to(ROOT).with_suffix("").parts)
            package = parts[-1] == "__init__"
            out[".".join(parts[:-1] if package else parts)] = (path.read_text(encoding="utf-8"), package)
    return out


def imports(node, module, package):
    """Names bound by imports in this node, not counting imports inside nested functions."""
    table, todo = {}, [node]
    while todo:
        n = todo.pop()
        if isinstance(n, ast.Import):
            table.update({a.asname or a.name.split(".")[0]: a.name if a.asname else a.name.split(".")[0] for a in n.names})
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            if n.level:
                parts = module.split(".")[: len(module.split(".")) - n.level + package]
                base = ".".join(parts + [base] if base else parts)
            table.update({a.asname or a.name: f"{base}.{a.name}" for a in n.names})
        elif isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
            if isinstance(n.value, ast.Call) and project(dotted(n.value)):
                table[n.targets[0].id] = dotted(n.value)
        if n is node or not isinstance(n, FUNCS):
            todo.extend(ast.iter_child_nodes(n))
    return table


def dotted(node):
    """The dotted name an expression spells, with import_module("x") read as x."""
    if isinstance(node, ast.Call) and (dotted(node.func) or "").endswith("import_module") and node.args:
        arg = node.args[0]
        return arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted(node.value)
        return base and f"{base}.{node.attr}"
    return None


def project(path):
    return path is not None and path.split(".")[0] in ("src", "scripts")


def resolve(path, mods, tops):
    """Turn a dotted path into (module, attribute chain) on a project module, or None.

    None means the path ends on an attribute of a class or other object, which
    moves with that object and so cannot be left behind.
    """
    parts = path.split(".")
    cut = next((c for c in range(len(parts) - 1, 0, -1) if ".".join(parts[:c]) in mods), 0)
    if not cut:
        return None
    module, rest = ".".join(parts[:cut]), parts[cut:]
    while len(rest) > 1:
        bound = tops[module].get(rest[0])
        if f"{module}.{rest[0]}" in mods or bound in mods:
            module, rest = bound if bound in mods else f"{module}.{rest[0]}", rest[1:]
        elif bound is None or project(bound):
            return None
        else:
            break  # an outside module such as httpx: the module must use the whole chain
    return module, ".".join(rest)


def bound_locally(fn):
    """Names a function binds for itself, other than by import or under a global statement."""
    a = fn.args
    names = {x.arg for x in a.posonlyargs + a.args + a.kwonlyargs + [a.vararg, a.kwarg] if x}
    declared, todo = set(), list(fn.body) if isinstance(fn.body, list) else [fn.body]
    while todo:
        n = todo.pop()
        if isinstance(n, ast.Global):
            declared.update(n.names)
        elif isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            names.add(n.id)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            names.add(n.name)
        if not isinstance(n, FUNCS + (ast.ClassDef,)):
            todo.extend(ast.iter_child_nodes(n))
    return names - declared


def reads(mods, trees, tops):
    """Every (module, attribute chain) that project code looks up when a function runs."""
    found = set()

    def chain(path, table, here):
        head, *rest = path.split(".")
        root = table.get(head, head if head in ("src", "scripts") else None)
        for i in range(len(rest) + 1):
            found.add((here, ".".join([head] + rest[:i])))
            if i and (root in mods or root in ("src", "scripts")):
                found.add(resolve(".".join([root] + rest[:i]), mods, tops))

    def visit(node, local, table, here, pkg):
        if isinstance(node, FUNCS):
            for x in node.args.defaults + node.args.kw_defaults + getattr(node, "decorator_list", []):
                if x:
                    visit(x, local, table, here, pkg)
            own = imports(node, here, pkg)
            inner, table = ((local or set()) | bound_locally(node)) - set(own), {**table, **own}
            for x in node.body if isinstance(node.body, list) else [node.body]:
                visit(x, inner, table, here, pkg)
            return
        if local is not None:
            path = dotted(node) if isinstance(getattr(node, "ctx", None), ast.Load) else None
            if isinstance(node, ast.Call) and dotted(node.func) == "getattr" and len(node.args) > 1:
                key = node.args[1]
                if isinstance(key, ast.Constant) and isinstance(key.value, str) and dotted(node.args[0]):
                    path = f"{dotted(node.args[0])}.{key.value}"
            if path and path.split(".")[0] not in local:
                chain(path, table, here)
            if isinstance(node, ast.ImportFrom):
                found.update(resolve(v, mods, tops) for v in imports(node, here, pkg).values())
        for child in ast.iter_child_nodes(node):
            visit(child, local, table, here, pkg)

    for m, (_, pkg) in mods.items():
        visit(trees[m], None, tops[m], m, pkg)
    return found - {None}


def patches(mods, tops, tests):
    """Every patch on a project module in the test sources, as {(module, chain): [file:line]}."""
    out = {}

    def visit(node, table, name):
        if isinstance(node, FUNCS):
            table = {**table, **imports(node, "", False)}
        if isinstance(node, ast.Call) and node.args:
            func, args = dotted(node.func) or "", node.args
            texts = [a.value if isinstance(a, ast.Constant) and isinstance(a.value, str) else None for a in args[:2]]
            target = None
            if func.endswith(".setattr") or func.endswith("patch.object"):
                base = dotted(args[0])
                if texts[0] and func.endswith(".setattr"):
                    target = texts[0]
                elif base and len(args) > 1 and texts[1] and base.split(".")[0] in table:
                    target = ".".join([table[base.split(".")[0]]] + base.split(".")[1:] + [texts[1]])
            elif func in ("patch", "mock.patch", "unittest.mock.patch"):
                target = texts[0]
            hit = resolve(target, mods, tops) if project(target) else None
            if hit:
                out.setdefault(hit, []).append(f"{name}:{node.lineno}")
        for child in ast.iter_child_nodes(node):
            visit(child, table, name)

    for name, src in tests.items():
        tree = ast.parse(src)
        visit(tree, imports(tree, "", False), name)
    return out


def dead_patches(mods, tests):
    trees = {m: ast.parse(src) for m, (src, _) in mods.items()}
    tops = {m: imports(trees[m], m, mods[m][1]) for m in mods}
    live = reads(mods, trees, tops)
    return {key: where for key, where in patches(mods, tops, tests).items() if key not in live}


def test_patches_reach_code():
    mods = read_tree("src", "scripts")
    tests = {str(p.relative_to(ROOT)): p.read_text(encoding="utf-8")
             for d in ("tests", "src/leaderboard/tests") for p in sorted((ROOT / d).glob("test_*.py"))}
    dead = dead_patches(mods, tests)
    new = {f"{m}.{n}: {', '.join(w)}" for (m, n), w in dead.items() if (m, n) not in KNOWN_DEAD}
    gone = {f"{m}.{n}" for (m, n) in KNOWN_DEAD if (m, n) not in dead}
    assert not new, "These patches change nothing the code reads:\n" + "\n".join(sorted(new))
    assert not gone, "These listed patches now reach code or no longer exist; remove them from KNOWN_DEAD:\n" + "\n".join(sorted(gone))


FETCH = "from src.b import fetch\n"
CASES = {  # name: (source of src.a, source of src.c, patch line, the dead patch the check must report)
    "moved, left as an import": (FETCH + "def run():\n    return 1\n", "", 'monkeypatch.setattr(a, "fetch", 1)', "fetch"),
    "called here": (FETCH + "def run():\n    return fetch()\n", "", 'monkeypatch.setattr(a, "fetch", 1)', None),
    "read only at import": (FETCH + "VALUE = fetch()\n", "", 'monkeypatch.setattr(a, "fetch", 1)', "fetch"),
    "bound as a default": (FETCH + "def run(get=fetch):\n    return get()\n", "", 'monkeypatch.setattr(a, "fetch", 1)', "fetch"),
    "hidden by a parameter": (FETCH + "def run(fetch):\n    return fetch()\n", "", 'monkeypatch.setattr(a, "fetch", 1)', "fetch"),
    "global only stored": ("cache = 0\ndef reset():\n    global cache\n    cache = 1\n", "", 'monkeypatch.setattr(a, "cache", 2)', "cache"),
    "global read": ("cache = 0\ndef get():\n    global cache\n    cache = cache or 1\n", "", 'monkeypatch.setattr(a, "cache", 2)', None),
    "outside module used": ("import httpx\ndef get():\n    return httpx.Client()\n", "", 'monkeypatch.setattr(a.httpx, "Client", 1)', None),
    "outside module left behind": ("import httpx\nfrom httpx import Client\ndef get():\n    return Client()\n", "",
                                   'monkeypatch.setattr(a.httpx, "Client", 1)', "httpx.Client"),
    "moved, caller imported it": ("def fetch():\n    pass\n", "from src.a import fetch\ndef run():\n    return fetch()\n",
                                  'patch("src.a.fetch")', "fetch"),
    "read as module.name": (FETCH, "from src import a\ndef run():\n    return a.fetch()\n", 'patch("src.a.fetch")', None),
    "read with getattr": (FETCH, "from src import a\ndef run():\n    return getattr(a, 'fetch')()\n", 'patch("src.a.fetch")', None),
    "imported when called": (FETCH, "def run():\n    from src.a import fetch\n    return fetch()\n", 'patch("src.a.fetch")', None),
    "import_module": (FETCH, "import importlib\ndef run():\n    return importlib.import_module('src.a').fetch()\n",
                      'patch("src.a.fetch")', None),
    "reached through an alias": (FETCH + "def run():\n    return fetch()\n", "from src import a\n",
                                 'patch.object(c.a, "fetch")', None),
}


@pytest.mark.parametrize("name", CASES)
def test_the_check_tells_dead_patches_from_live_ones(name):
    a, c, line, dead = CASES[name]
    mods = {"src": ("", True), "src.a": (a, False), "src.b": ("def fetch():\n    pass\n", False), "src.c": (c, False)}
    test = "def test_it(monkeypatch):\n    from src import a, c\n    " + line + "\n"
    assert set(dead_patches(mods, {"test_x.py": test})) == ({("src.a", dead)} if dead else set())


def test_every_src_module_imports_first_on_its_own():
    """A fresh process per module, so an import cycle shows whichever module is imported first."""
    def load(name):
        done = subprocess.run([sys.executable, "-c", f"import {name}"], cwd=ROOT, capture_output=True, text=True)
        return f"{name}: {done.stderr.strip()[-1500:]}" if done.returncode else None

    with ThreadPoolExecutor(max_workers=8) as pool:
        failed = [f for f in pool.map(load, sorted(read_tree("src"))) if f]
    assert not failed, "\n\n".join(failed)
