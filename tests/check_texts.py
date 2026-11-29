import ast, json, pathlib, string, sys

root = pathlib.Path(__file__).parent.parent
tree = ast.parse((root / "main-v6.py").read_text(encoding="utf-8"))
tr = json.loads((root / "translations.json").read_text(encoding="utf-8"))

def fields(text):
    out = set()
    try:
        for _, name, _, _ in string.Formatter().parse(text):
            if name:
                out.add(name.split(".")[0].split("[")[0])
    except ValueError:
        pass
    return out

missing, mismatch, nokw = [], [], []
for node in ast.walk(tree):
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "txt"):
        continue
    if len(node.args) < 2 or not (isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)):
        continue
    key = node.args[1].value
    if any(k.arg is None for k in node.keywords):
        continue
    given = {k.arg for k in node.keywords}
    if key not in tr:
        missing.append((node.lineno, key))
        continue
    for lang, text in tr[key].items():
        if not isinstance(text, str):
            continue
        need = fields(text)
        if need - given:
            mismatch.append((node.lineno, key, lang, sorted(need - given)))

print("missing keys:", len(missing))
for m in missing[:40]:
    print("  ", m)
print("placeholder not supplied:", len(mismatch))
for m in mismatch[:60]:
    print("  ", m)
sys.exit(1 if missing or mismatch else 0)
