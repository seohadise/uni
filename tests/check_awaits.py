import ast, pathlib, sys

root = pathlib.Path(__file__).parent.parent
tree = ast.parse((root / "main-v6.py").read_text(encoding="utf-8"))
async_names = {n.name for n in tree.body if isinstance(n, ast.AsyncFunctionDef)}
sync_names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}

problems = []

class V(ast.NodeVisitor):
    def __init__(self):
        self.in_async = []

    def visit_AsyncFunctionDef(self, node):
        self.in_async.append(True)
        self.generic_visit(node)
        self.in_async.pop()

    def visit_FunctionDef(self, node):
        self.in_async.append(False)
        self.generic_visit(node)
        self.in_async.pop()

    def visit_Expr(self, node):
        v = node.value
        if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id in async_names:
            problems.append((node.lineno, "bare call of async function", v.func.id))
        self.generic_visit(node)

    def visit_Await(self, node):
        v = node.value
        if isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id in sync_names and v.func.id not in async_names:
            problems.append((node.lineno, "await on sync function", v.func.id))
        self.generic_visit(node)

V().visit(tree)
for p in problems:
    print(p)
print("problems:", len(problems))
sys.exit(1 if problems else 0)
