"""Read-only facts about a codebase. Never runs project code, writes files, or opens .env files.

python scan.py REPO                    overview
python scan.py REPO --impact FILE...   which files import FILE, directly and indirectly
"""
import argparse
import ast
import json
import os
import posixpath
import re
import subprocess
import sys
import warnings
from collections import Counter, defaultdict

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

MAX_BYTES = 1_000_000
LARGE_FILE_LINES = 500
ALWAYS_SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", ".next", ".nuxt", ".svelte-kit"}
# Only skipped without git: these are usually build output, but a tracked one may be real source.
SKIP_WITHOUT_GIT = {"dist", "build", "out", "target", "vendor", "bin", "obj", "coverage", ".cache",
                    ".tox", ".idea", ".gradle", ".turbo", ".mypy_cache", ".pytest_cache", "env"}

LANGUAGES = {
    ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript", ".cts": "TypeScript",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".vue": "Vue", ".svelte": "Svelte", ".astro": "Astro", ".py": "Python", ".go": "Go",
    ".rs": "Rust", ".java": "Java", ".kt": "Kotlin", ".cs": "C#", ".rb": "Ruby", ".php": "PHP",
    ".swift": "Swift", ".dart": "Dart", ".scala": "Scala", ".ex": "Elixir", ".exs": "Elixir",
    ".c": "C", ".h": "C/C++", ".cc": "C++", ".cpp": "C++", ".hpp": "C++", ".sh": "Shell",
    ".ps1": "PowerShell", ".sql": "SQL", ".prisma": "Prisma", ".graphql": "GraphQL",
    ".gql": "GraphQL", ".css": "CSS", ".scss": "CSS", ".html": "HTML",
}
JS_ORDER = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte", ".astro")
JS = set(JS_ORDER)
MARKUP = {".css", ".scss", ".html"}

FRAMEWORKS = {
    "next": "Next.js", "react": "React", "react-native": "React Native", "expo": "Expo", "vue": "Vue",
    "nuxt": "Nuxt", "svelte": "Svelte", "@sveltejs/kit": "SvelteKit", "@angular/core": "Angular",
    "astro": "Astro", "vite": "Vite", "electron": "Electron", "express": "Express", "fastify": "Fastify",
    "koa": "Koa", "hono": "Hono", "@nestjs/core": "NestJS", "prisma": "Prisma", "@prisma/client": "Prisma",
    "typeorm": "TypeORM", "drizzle-orm": "Drizzle", "mongoose": "Mongoose", "sequelize": "Sequelize",
    "@supabase/supabase-js": "Supabase", "firebase": "Firebase", "firebase-admin": "Firebase",
    "firebase-functions": "Firebase Functions", "graphql": "GraphQL", "@trpc/server": "tRPC",
    "tailwindcss": "Tailwind CSS", "jest": "Jest", "vitest": "Vitest", "@playwright/test": "Playwright",
    "django": "Django", "djangorestframework": "Django REST Framework", "flask": "Flask",
    "fastapi": "FastAPI", "sqlalchemy": "SQLAlchemy", "sqlmodel": "SQLModel", "alembic": "Alembic",
    "celery": "Celery", "pytest": "pytest", "streamlit": "Streamlit", "pymongo": "MongoDB",
    "torch": "PyTorch", "tensorflow": "TensorFlow", "scikit-learn": "scikit-learn",
    "github.com/gin-gonic/gin": "Gin", "github.com/labstack/echo/v4": "Echo", "gorm.io/gorm": "GORM",
    "axum": "Axum", "actix-web": "Actix Web", "rocket": "Rocket", "diesel": "Diesel", "sqlx": "SQLx",
    "spring-boot-starter-web": "Spring Boot", "spring-boot-starter": "Spring Boot",
    "rails": "Rails", "sinatra": "Sinatra", "laravel/framework": "Laravel", "symfony/framework-bundle": "Symfony",
}
AUTH_DEP = re.compile(
    r"auth(?!or(?!iz))|jwt|jsonwebtoken|\bjose\b|passport|bcrypt|argon2|passlib|oauth|clerk|"
    r"express-session|iron-session|devise|spring-boot-starter-security|supabase|^firebase(-admin)?$", re.I)
AUTH_PATH = re.compile(
    r"auth(?!or(?!iz))|session|jwt|log-?in|sign-?in|passport|permission|middleware|guard|oauth", re.I)
AUTH_CODE = re.compile(
    r"\bjwt\.\w+\(|jsonwebtoken|\bbcrypt|\bargon2|passport\.\w+\(|getServerSession|OAuth2PasswordBearer|"
    r"login_required|IsAuthenticated|@PreAuthorize|SecurityFilterChain|signInWith\w+|onAuthStateChanged|"
    r"verifyIdToken|auth\.getUser\(|check_password_hash|express-session|req\.session\b")

TEST_FILE = re.compile(
    r"(^|/)(tests?|__tests__|specs?|e2e)/|[._-](test|spec)\.\w+$|(^|/)test_[^/]*\.py$|_test\.go$|Tests?\.(java|kt|cs)$")
ENTRY_FILE = re.compile(r"^(main|server|app|index|manage|wsgi|asgi|cli|__main__|Program|\w*Application)\.\w+$")
TOOLING = re.compile(
    r"(^|/)(Dockerfile[^/]*|(docker-)?compose[^/]*\.ya?ml|Makefile|Jenkinsfile|\.gitlab-ci\.yml|vercel\.json|"
    r"netlify\.toml|firebase\.json|serverless\.ya?ml|turbo\.json|nx\.json|pnpm-workspace\.yaml|pytest\.ini|tox\.ini|"
    r"(jest|vitest|playwright|cypress|next|vite|webpack)\.config\.\w+)$|^\.github/workflows/|\.tf$")
DOCS = re.compile(r"(^|/)(README|CONTRIBUTING|ARCHITECTURE|AGENTS|CLAUDE|GEMINI)(\.\w+)?$|(^|/)(adrs?|decisions)/[^/]+\.md$", re.I)
API_SPEC = re.compile(r"(^|/)(openapi|swagger)[^/]*\.(ya?ml|json)$|\.(graphql|gql|proto)$", re.I)
MIGRATIONS = re.compile(r"^(.*?(?:^|/)(?:migrations?|migrate|alembic/versions))/")
NEXT_ROUTE = re.compile(r"(?:^|/)app/(?:(.*)/)?route\.[jt]sx?$")
NEXT_PAGES_API = re.compile(r"(?:^|/)pages/(api/.*?)(?:/index)?\.[jt]sx?$")

TODO = re.compile(r"(?:#|//|/\*|\*|<!--|--).{0,80}?\b(TODO|FIXME|HACK|XXX)\b")
JS_IMPORT = re.compile(
    r"\bfrom\s*['\"]([^'\"\n]+)['\"]|\bimport\s*\(?\s*['\"]([^'\"\n]+)['\"]|\brequire\s*\(\s*['\"]([^'\"\n]+)['\"]")
JS_ROUTE = re.compile(
    r"\b(?:app|server|fastify|routes?|\w*[rR]outer|\w*App)\s*\.(get|post|put|patch|delete|all|route|use)"
    r"\(\s*['\"`](/[^'\"`\n]*)")
NEST_ROUTE = re.compile(r"@(Get|Post|Put|Patch|Delete|Controller)\(\s*(?:['\"]([^'\"\n]*)['\"])?")
NEXT_METHOD = re.compile(r"export\s+(?:async\s+)?(?:function|const)\s+(GET|POST|PUT|PATCH|DELETE)\b")
PY_ROUTE = re.compile(r"@\w+(?:\.\w+)*\.(get|post|put|patch|delete|route|websocket|api_route)\(\s*['\"]([^'\"\n]*)")
PY_MOUNT = re.compile(r"\b(?:url_)?(prefix)\s*=\s*['\"](/[^'\"\n]*)")
DJANGO_ROUTE = re.compile(r"\b((?:re_)?path)\(\s*r?['\"]([^'\"\n]*)")
SPRING_ROUTE = re.compile(
    r"@(Get|Post|Put|Patch|Delete|Request)Mapping\b(?:\(\s*(?:(?:value|path)\s*=\s*)?\{?\s*\"([^\"\n]*)\")?")
VERBS = {"use": "MOUNT", "prefix": "MOUNT", "controller": "MOUNT", "request": "MOUNT", "path": "ROUTE", "re_path": "ROUTE"}

SQL_TABLE = re.compile(r"\bcreate\s+table\s+(?:if\s+not\s+exists\s+)?([\w.\"`\[\]]+)\s*\(", re.I)
SCHEMAS = [  # (extensions, text the file must contain, pattern)
    ({".prisma"}, "", re.compile(r"^model\s+(\w+)", re.M)),
    ({".py"}, "models", re.compile(r"^class\s+(\w+)\([^)\n]*\bmodels\.Model\b", re.M)),
    ({".py"}, "__tablename__", re.compile(r"__tablename__\s*=\s*['\"](\w+)")),
    ({".py"}, "SQLModel", re.compile(r"^class\s+(\w+)\([^)\n]*table\s*=\s*True", re.M)),
    (JS | {".java", ".kt"}, "@Entity", re.compile(r"@Entity\b[\s\S]{0,300}?\bclass\s+(\w+)")),
    (JS, "mongoose", re.compile(r"\bmodel(?:<[^>\n]*>)?\(\s*['\"](\w+)['\"]")),
    (JS, "Table(", re.compile(r"\b(?:pg|mysql|sqlite)Table\(\s*['\"](\w+)")),
]


def ext(path):
    return posixpath.splitext(path)[1].lower()


def is_env(path):
    name = posixpath.basename(path).lower()
    return name.startswith(".env") or name.endswith(".env")


def label(path):
    return f"{path} (test)" if TEST_FILE.search(path) else path


# ---------- files ----------

def list_files(root, warn):
    """Repo-relative posix paths. Uses git so ignored files stay out, else walks the folder."""
    try:
        # A repo's own config can name an fsmonitor program that git would run: switch it off.
        result = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", root, "ls-files", "-coz", "--exclude-standard"],
            capture_output=True)
        names = os.fsdecode(result.stdout).split("\0") if result.returncode == 0 else []
    except OSError:
        names = []
    names = sorted({n for n in names if n})
    if not names:
        skipped = set()
        for folder, dirs, files in os.walk(root):
            keep = []
            for d in dirs:
                full = os.path.join(folder, d)
                if d in ALWAYS_SKIP | SKIP_WITHOUT_GIT:
                    skipped.add(d)
                elif os.path.normcase(os.path.realpath(full)) == os.path.normcase(full):  # not a link or junction
                    keep.append(d)
            dirs[:] = keep
            names += [os.path.relpath(os.path.join(folder, f), root).replace(os.sep, "/") for f in files]
        names.sort()
        warn.append("not listed by git, so .gitignore was not applied"
                    + (f"; skipped folders named: {', '.join(sorted(skipped))}" if skipped else ""))
    inside = os.path.normcase(os.path.join(root, ""))
    found = []
    for name in names:
        if ALWAYS_SKIP & set(name.split("/")):
            continue
        full = os.path.join(root, name)
        if os.path.isdir(full):
            warn.append(f"{name}: nested repo or submodule, not scanned")
        elif os.path.isfile(full) and os.path.normcase(os.path.realpath(full)).startswith(inside):
            found.append(name)
    return found


def read(root, name, warn):
    """File text, or None when it is binary, too large, generated or unreadable."""
    full = os.path.join(root, name)
    try:
        if os.path.getsize(full) > MAX_BYTES:
            if ext(name) in LANGUAGES:
                warn.append(f"{name}: over 1 MB, not read")
            return None
        with open(full, "rb") as handle:
            data = handle.read()
    except OSError as error:
        warn.append(f"{name}: could not be read ({error.strerror})")
        return None
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # PowerShell writes UTF-16 by default
        return data.decode("utf-16", "replace")
    if b"\0" in data[:8192]:
        return None
    text = data.decode("utf-8-sig", "replace")
    if ext(name) in LANGUAGES and len(text) > 5000 and len(text) / (text.count("\n") + 1) > 500:
        warn.append(f"{name}: looks minified or generated, not read")
        return None
    return text


# ---------- manifests ----------

def load_jsonc(text):
    text = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m[1] or "", text, flags=re.S)
    text = re.sub(r'("(?:\\.|[^"\\])*")|,(?=\s*[}\]])', lambda m: m[1] or "", text)
    return json.loads(text)


def requirement_names(lines):
    """Package names only: a requirement line can hold a URL with credentials."""
    for line in lines:
        match = re.match(r"\s*([A-Za-z0-9][\w.-]*)", line)
        if match and ("://" not in line or re.match(r"\s*[\w.\-\[\],]+\s*@", line)):
            yield match[1].lower()


def load_toml(text):
    if tomllib is None:
        raise ValueError("TOML needs Python 3.11+")
    return tomllib.loads(text)


def manifest(name, text):
    """(dependency names, script names) for a manifest, or None if the file is not one."""
    base = posixpath.basename(name)
    if base == "package.json":
        data = json.loads(text)
        deps = [d for key in ("dependencies", "devDependencies", "peerDependencies") for d in data.get(key) or {}]
        return deps, list(data.get("scripts") or {})
    if base == "pyproject.toml":
        data = load_toml(text)
        project, poetry = data.get("project", {}), data.get("tool", {}).get("poetry", {})
        lines = list(project.get("dependencies", []))
        for group in [*project.get("optional-dependencies", {}).values(), *data.get("dependency-groups", {}).values()]:
            lines += [item for item in group if isinstance(item, str)]
        lines += poetry.get("dependencies", {})
        for group in poetry.get("group", {}).values():
            lines += group.get("dependencies", {})
        return [d for d in requirement_names(lines) if d != "python"], list(project.get("scripts", {}))
    if re.match(r"requirements.*\.txt$", base):
        return list(requirement_names(text.splitlines())), []
    if base == "Cargo.toml":
        data = load_toml(text)
        tables = [data, data.get("workspace", {})]
        return [d for t in tables for k in ("dependencies", "dev-dependencies") for d in t.get(k, {})], []
    if base == "composer.json":
        data = json.loads(text)
        return [*(data.get("require") or {}), *(data.get("require-dev") or {})], list(data.get("scripts") or {})
    patterns = {
        "go.mod": r"^\s*(?:require\s+)?([\w.-]+\.[\w.-]+/\S+)\s+v\d",
        "pom.xml": r"<dependency>[\s\S]{0,300}?<artifactId>([^<]+)<",
        "Gemfile": r"^\s*gem\s+['\"]([^'\"]+)",
    }
    pattern = patterns.get(base)
    if base.startswith("build.gradle"):
        pattern = r"^\s*\w*(?:[iI]mplementation|api|Only)\s*\(?\s*['\"][^:'\"]+:([^:'\"]+)"
    elif base.endswith(".csproj"):
        pattern = r"<PackageReference\s+Include=\"([^\"]+)"
    return (re.findall(pattern, text, re.M), []) if pattern else None


# ---------- imports ----------

def python_imports(text):
    """(level, module, names) per import; names is None for a plain `import x`."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield 0, alias.name, None
        elif isinstance(node, ast.ImportFrom):
            yield node.level, node.module or "", [alias.name for alias in node.names]


class Resolver:
    def __init__(self, files, configs, packages, root_name):
        self.files = set(files)
        self.root_package = root_name if "__init__.py" in self.files else None
        self.python_folders = set()
        for name in files:
            while name.endswith(".py") or name in self.python_folders:
                name = posixpath.dirname(name)
                if not name or name in self.python_folders:
                    break
                self.python_folders.add(name)
        self.packages = packages  # workspace package name -> folder
        self.aliases = defaultdict(list)  # folder -> [(pattern, target)]
        for name, config in configs.items():
            folder = posixpath.dirname(name)
            options = config.get("compilerOptions") or {}
            base = posixpath.join(folder, options.get("baseUrl") or ".")
            for pattern, targets in (options.get("paths") or {}).items():
                self.aliases[folder] += [(pattern, posixpath.join(base, t)) for t in targets]
            if options.get("baseUrl"):
                self.aliases[folder].append(("*", posixpath.join(base, "*")))

    def js_file(self, path):
        path = posixpath.normpath(path)
        stem, suffix = posixpath.splitext(path)
        options = [path, *(path + e for e in JS_ORDER), *(f"{path}/index{e}" for e in JS_ORDER)]
        if suffix in (".js", ".jsx", ".mjs", ".cjs"):  # TypeScript sources are imported as .js
            options += [stem + e for e in (".ts", ".tsx", ".mts", ".cts")]
        return next((o for o in options if o in self.files), None)

    def js(self, source, spec):
        """(file or None, whether the import was meant to be local)"""
        spec = spec.split("?")[0]
        folder = posixpath.dirname(source)
        if spec.startswith("."):
            return self.js_file(posixpath.join(folder, spec)), True
        meant_local = False
        while True:
            # shortcut: tsconfig "extends" is not followed, add when an alias only lives in a shared base
            for pattern, target in self.aliases.get(folder, ()):
                head, star, tail = pattern.partition("*")
                if spec == pattern or (star and spec.startswith(head) and spec.endswith(tail)):
                    middle = spec[len(head):len(spec) - len(tail)] if star else ""
                    hit = self.js_file(target.replace("*", middle))
                    if hit:
                        return hit, True
                    meant_local = meant_local or bool(head)
            if not folder:
                break
            folder = posixpath.dirname(folder)
        parts = spec.split("/")
        size = 2 if spec.startswith("@") else 1
        package, rest = "/".join(parts[:size]), "/".join(parts[size:])
        if package in self.packages:
            home = self.packages[package]
            for base in (home, posixpath.join(home, "src")):
                hit = self.js_file(posixpath.join(base, rest))
                if hit:
                    return hit, True
            return None, True
        return None, meant_local

    def module(self, base, dotted):
        path = posixpath.normpath(posixpath.join(base, dotted.replace(".", "/")))
        return next((o for o in (path + ".py", path + "/__init__.py") if o in self.files), None)

    def python(self, source, level, module, names):
        """(files, whether a local import is missing)"""
        folder = posixpath.dirname(source)
        if level:
            for _ in range(level - 1):
                folder = posixpath.dirname(folder)
            bases = [folder]
        elif self.root_package and module.split(".")[0] == self.root_package:  # the repo folder is the package
            module, bases = module.partition(".")[2], [""]
        else:
            ancestors = [folder]
            while ancestors[-1]:
                ancestors.append(posixpath.dirname(ancestors[-1]))
            # A package's own folder is not on sys.path, so `import logging` there means the stdlib.
            bases = [b for a in ancestors if posixpath.join(a, "__init__.py") not in self.files
                     for b in (a, posixpath.join(a, "src"))]
        for base in bases:
            own = self.module(base, module) if module else self.module(base, "__init__")
            if names is None:
                if own:
                    return {own}, False
                continue
            subs = [self.module(base, f"{module}.{n}" if module else n) for n in names]
            hits = {s for s in subs if s}
            if own and not all(subs):
                hits.add(own)
            if hits:
                return hits, not own and not all(subs)
        top = module.split(".")[0]
        return set(), bool(level) or any(posixpath.join(b, top) in self.python_folders for b in bases)


def reach(start, graph):
    """{file: distance} for everything reachable from start, start excluded."""
    seen, frontier, depth = {s: 0 for s in start}, list(start), 0
    while frontier:
        depth += 1
        frontier = [n for n in {m for f in frontier for m in graph.get(f, ())} if n not in seen]
        seen.update((n, depth) for n in frontier)
    return {f: d for f, d in seen.items() if d}


def cycles(graph):
    """Groups of files that import each other (Kosaraju, iterative so deep repos do not overflow)."""
    order, seen = [], set()
    for start in graph:
        stack = [(start, iter(graph[start]))] if start not in seen else []
        seen.add(start)
        while stack:
            node, children = stack[-1]
            child = next((c for c in children if c not in seen), None)
            if child is None:
                order.append(node)
                stack.pop()
            else:
                seen.add(child)
                stack.append((child, iter(graph.get(child, ()))))
    reverse = reversed_graph(graph)
    groups, done = [], set()
    for node in reversed(order):
        if node in done:
            continue
        group, stack = [], [node]
        done.add(node)
        while stack:
            current = stack.pop()
            group.append(current)
            for parent in reverse.get(current, ()):
                if parent not in done:
                    done.add(parent)
                    stack.append(parent)
        if len(group) > 1:
            groups.append(sorted(group))
    return sorted(groups, key=len, reverse=True)


def reversed_graph(graph):
    reverse = defaultdict(set)
    for source, targets in graph.items():
        for target in targets:
            reverse[target].add(source)
    return reverse


# ---------- scan ----------

def find_routes(name, text):
    suffix = ext(name)
    patterns = []
    if suffix in JS:
        patterns = [JS_ROUTE] + ([NEST_ROUTE] if "@nestjs/" in text else [])
        next_route = NEXT_ROUTE.search(name)
        if next_route:
            url = "/" + re.sub(r"\([^)/]*\)/?", "", next_route[1] or "").rstrip("/")
            for match in NEXT_METHOD.finditer(text):
                yield match.start(), f"{match[1]} {url}"
        pages = NEXT_PAGES_API.search(name)
        if pages:
            yield 0, f"ROUTE /{pages[1]}"
    elif suffix == ".py":
        patterns = [PY_ROUTE] + ([PY_MOUNT] if re.search(r"APIRouter|include_router|Blueprint", text) else [])
        if "urlpatterns" in text:
            patterns.append(DJANGO_ROUTE)
    elif suffix in (".java", ".kt"):
        patterns = [SPRING_ROUTE]
    for pattern in patterns:
        for match in pattern.finditer(text):
            verb = match[1].lower()
            yield match.start(), f"{VERBS.get(verb, verb.upper())} {(match[2] or '/')[:100]}"


def scan(root):
    warn = []
    files = list_files(root, warn)
    facts = {k: [] for k in ("manifests", "schemas", "routes", "auth", "todos", "large")}
    facts.update(files=files, warnings=warn, languages=defaultdict(Counter), folders=defaultdict(Counter))
    js_specs, py_specs, configs, packages = {}, {}, {}, {}

    for name in files:
        suffix = ext(name)
        language = LANGUAGES.get(suffix)
        top = name.split("/")[0] + "/" if "/" in name else "(root)"
        facts["folders"][top]["files"] += 1
        if is_env(name):
            continue
        base = posixpath.basename(name)
        is_config = re.match(r"(tsconfig|jsconfig)[^/]*\.json$", base)
        is_manifest = is_config or suffix in (".json", ".toml", ".txt", ".xml", ".gradle", ".kts", ".csproj") \
            or base in ("go.mod", "Gemfile")
        if language:
            facts["languages"][language]["files"] += 1
        elif not is_manifest:
            continue
        text = read(root, name, warn)
        if text is None:
            continue

        if is_manifest:
            try:
                if is_config:
                    configs[name] = load_jsonc(text)
                    continue
                parsed = manifest(name, text)
                if parsed:
                    facts["manifests"].append((name, *parsed))
                if base == "package.json" and json.loads(text).get("name"):
                    packages[json.loads(text)["name"]] = posixpath.dirname(name)
            except Exception as error:  # any malformed manifest: report it and carry on
                warn.append(f"{name}: could not be parsed ({type(error).__name__}: {error})")
        if not language:
            continue

        lines = len(text.splitlines())
        facts["languages"][language]["lines"] += lines
        facts["folders"][top]["lines"] += lines
        if suffix in MARKUP:
            continue

        def at(position):
            return f"{name}:{text.count(chr(10), 0, position) + 1}"

        is_test = TEST_FILE.search(name)
        if lines > LARGE_FILE_LINES:
            facts["large"].append((lines, name))
        facts["todos"] += [f"{at(m.start(1))} {m[1]}" for m in TODO.finditer(text)]
        if not is_test:
            facts["routes"] += [f"{at(p)} {route}" for p, route in find_routes(name, text)]
            hits = [(m.start(1), m[1].strip('"`[]')) for m in SQL_TABLE.finditer(text)]
            for suffixes, needle, pattern in SCHEMAS:
                if suffix in suffixes and needle in text:
                    hits += [(m.start(1), m[1]) for m in pattern.finditer(text)]
            facts["schemas"] += [f"{at(p)} {table}" for p, table in hits]
            code = AUTH_CODE.search(text)
            if code:
                facts["auth"].append(f"{at(code.start())} {code[0][:60]}")
            elif AUTH_PATH.search(name):
                facts["auth"].append(f"{name} (by name)")

        if suffix in JS:
            js_specs[name] = {next(filter(None, m.groups())) for m in JS_IMPORT.finditer(text)}
        elif suffix == ".py":
            try:
                py_specs[name] = list(python_imports(text))
            except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
                warn.append(f"{name}: could not be parsed ({type(error).__name__}), its imports are missing")

    configs = {n: c for n, c in configs.items() if isinstance(c, dict)}
    resolver = Resolver(files, configs, packages, os.path.basename(root))
    graph, unresolved = {}, []
    for name, specs in js_specs.items():
        graph[name] = set()
        for spec in specs:
            target, local = resolver.js(name, spec)
            if target:
                graph[name].add(target)
            elif local:
                unresolved.append(f"{name} -> {spec}")
    for name, specs in py_specs.items():
        graph[name] = set()
        for level, module, names in specs:
            targets, missing = resolver.python(name, level, module, names)
            graph[name] |= targets
            if missing:
                suffix = f" ({', '.join(names)})" if names else ""
                unresolved.append(f"{name} -> {'.' * level}{module}{suffix}")
    for name in graph:
        graph[name].discard(name)
    facts.update(graph=graph, unresolved=sorted(unresolved))
    return facts


# ---------- output ----------

def section(title, items, limit=40, empty="none found"):
    items = list(items)
    print(f"\n## {title} ({len(items)})")
    for item in items[:limit]:
        print(f"- {item}")
    if len(items) > limit:
        print(f"- ... {len(items) - limit} more not shown")
    if not items:
        print(empty)


def short(names, limit=30):
    names = sorted(set(names))
    return ", ".join(names[:limit]) + (f", ... {len(names) - limit} more" if len(names) > limit else "")


def counts(groups):
    ranked = sorted(groups.items(), key=lambda g: (-g[1]["lines"], -g[1]["files"]))
    return [f"{key}: {c['files']} files, {c['lines']} lines" for key, c in ranked]


def overview(root, facts):
    files, graph = facts["files"], facts["graph"]
    deps = {d.lower(): d for _, names, _ in facts["manifests"] for d in names}
    print(f"# {os.path.basename(root)}: {len(files)} files")
    print("\nPattern matches are leads to confirm by reading, not proof. An empty section is not proof of absence.")
    section("Languages", counts(facts["languages"]))
    section("Top-level folders", counts(facts["folders"]), 25)
    section("Frameworks", sorted({FRAMEWORKS[d] for d in deps if d in FRAMEWORKS}))
    section("Dependencies by manifest",
            (f"{name} ({len(set(names))}): {short(names)}" for name, names, _ in facts["manifests"]), 25)
    section("Docs to read", filter(DOCS.search, files), 20)
    section("Entry points", [
        *(f"{name} scripts: {short(scripts)}" for name, _, scripts in facts["manifests"] if scripts),
        *sorted((f for f in files if ENTRY_FILE.match(posixpath.basename(f)) and ext(f) in LANGUAGES
                 and ext(f) not in MARKUP and not TEST_FILE.search(f)
                 and f.count("/") <= (1 if "index." in f else 4)), key=lambda f: (f.count("/"), f))], 25)
    section("Build, deploy and test config", filter(TOOLING.search, files), 25)
    section("Environment files (names only, not opened)", filter(is_env, files), 15)
    folders = Counter(m[1] for m in map(MIGRATIONS.match, files) if m)
    section("Database schemas", [*(f"{d}/ migrations: {n} files" for d, n in folders.items()), *facts["schemas"]], 60)
    section("API routes", [*filter(API_SPEC.search, files), *facts["routes"]], 80,
            "none found (detects Express-style, NestJS, Next.js, FastAPI/Flask, Django, Spring)")
    section("Auth", [*(f"dependency: {d}" for d in sorted(deps.values()) if AUTH_DEP.search(d)), *facts["auth"]])

    importers = {f: len(s) for f, s in reversed_graph(graph).items()}
    section("Most imported files (JS/TS and Python only)",
            (f"{f}: imported by {n}" for f, n in sorted(importers.items(), key=lambda i: (-i[1], i[0])) if n > 1), 15)
    section("Import cycles (type-only imports count)",
            (f"{len(g)} files: {' <-> '.join(g[:6])}{' ...' if len(g) > 6 else ''}" for g in cycles(graph)), 10)

    section(f"Files over {LARGE_FILE_LINES} lines",
            (f"{name}: {lines} lines" for lines, name in sorted(facts["large"], reverse=True)), 15)
    section("TODO, FIXME, HACK, XXX", facts["todos"], 20)
    tests = sum(bool(TEST_FILE.search(f)) and ext(f) in LANGUAGES for f in files)
    present = set(files)
    locks = ("package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb", "npm-shrinkwrap.json")
    gaps = [] if tests else ["no test files found"]
    for name, names, _ in facts["manifests"]:
        parts = name.split("/")
        if parts[-1] == "package.json" and names and not any(
                "/".join([*parts[:i], lock]) in present for i in range(len(parts)) for lock in locks):
            gaps.append(f"{name}: no lockfile")
    section("Project gaps", gaps)
    print(f"\nTest files: {tests}")


def impact(facts, targets):
    reverse = reversed_graph(facts["graph"])
    found = reach(targets, reverse)
    print(f"# Impact of {', '.join(targets)}")
    for target in targets:
        if ext(target) not in JS | {".py"}:
            print(f"\n{target}: references from this file type are not mapped. Search for its names instead.")
    if not found:
        print("\nNo importers found. It may be an entry point, loaded by a framework, or imported dynamically.")
    direct = sorted(f for f, d in found.items() if d == 1)
    indirect = sorted((d, f) for f, d in found.items() if d > 1)
    section("Direct dependents", map(label, direct), 200)
    section("Indirect dependents", (f"{label(f)}, {d} steps away" for d, f in indirect), 100)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("repo")
    parser.add_argument("--impact", nargs="+", metavar="FILE", help="path relative to REPO, or absolute")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")

    root = os.path.realpath(args.repo)
    if not os.path.isdir(root):
        parser.error(f"not a folder: {args.repo}")
    facts = scan(root)
    if args.impact:
        known = {os.path.normcase(f): f for f in facts["files"]}
        targets = []
        for given in args.impact:
            full = os.path.realpath(os.path.join(root, given))
            try:
                key = os.path.normcase(os.path.relpath(full, root))
            except ValueError:  # another drive on Windows
                key = None
            target = known.get(key)
            if not target:
                parser.error(f"not a scanned file in {root}: {given}")
            targets.append(target)
        impact(facts, targets)
    else:
        overview(root, facts)
    section("Local imports that did not resolve (missing from the import map)", facts["unresolved"], 15, "none")
    section("Skipped or incomplete", facts["warnings"], 25, "none")


if __name__ == "__main__":
    main()
