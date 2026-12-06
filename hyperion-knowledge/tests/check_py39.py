"""Gate: every .py of the skill must parse as Python 3.9 and avoid newer-only features.  Prints OK or the problems."""
import ast
import os
import sys

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def problems_in(path):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    try:
        tree = ast.parse(src, filename=path, feature_version=(3, 9))
    except SyntaxError as e:
        return [f"{path}:{e.lineno}: not Python 3.9 syntax: {e.msg}"]
    out = []
    future = "from __future__ import annotations" in src

    def union_in_annotation(node):
        return any(isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr) for n in ast.walk(node))

    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not future:
            anns = [a.annotation for a in n.args.args + n.args.kwonlyargs if a.annotation] + ([n.returns] if n.returns else [])
            if any(union_in_annotation(a) for a in anns):
                out.append(f"{path}:{n.lineno}: 'X | Y' in an annotation needs Python 3.10 (use Optional/Union)")
        if isinstance(n, ast.Call):
            fn = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
            kws = {k.arg for k in n.keywords}
            if fn == "zip" and "strict" in kws:
                out.append(f"{path}:{n.lineno}: zip(strict=) needs Python 3.10")
            if fn == "dataclass" and kws & {"slots", "kw_only"}:
                out.append(f"{path}:{n.lineno}: dataclass(slots=/kw_only=) needs Python 3.10")
            if fn in ("pairwise", "aiter", "anext"):
                out.append(f"{path}:{n.lineno}: {fn}() needs Python 3.10")
    return out


def main():
    problems = []
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "fixtures")]
        for name in files:
            if name.endswith(".py"):
                problems += problems_in(os.path.join(base, name))
    for p in problems:
        print(p)
    print("OK" if not problems else "FAILED")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
