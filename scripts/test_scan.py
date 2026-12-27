"""Run: python test_scan.py"""
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
import scan

SCAN = Path(scan.__file__)

FILES = {
    "package.json": '{"dependencies": {"express": "4", "jsonwebtoken": "9"}, "scripts": {"dev": "node src/server.ts"}}',
    "tsconfig.json": '{\n  // comment\n  "compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["src/*"],}}\n}',
    "src/server.ts": "import { login } from './routes/login'\nimport './style.css'\n",
    "src/routes/login.ts": "import { sign } from '@/auth/session'\nrouter.post('/login', h)\n// TODO: rate limit\n",
    "src/auth/session.ts": "import {\n  db,\n} from '../db/index.js'\nexport const sign = 1\n",
    "src/db/index.ts": "export const db = 1\n",
    "src/auth/session.test.ts": "import { sign } from './session'\n",
    "src/a.js": "const b = require('./b')\n",
    "src/b.js": "const a = require('./a')\n",
    "prisma/schema.prisma": "model User {\n  id Int @id\n}\n",
    "api/requirements.txt": "fastapi==0.110\nsqlalchemy>=2\n",
    "api/src/shop/__init__.py": "",
    "api/src/shop/models.py": "class Order(Base):\n    __tablename__ = 'orders'\n",
    "api/src/shop/main.py": "from . import models\n@app.get('/orders')\ndef orders(): ...\n",
    "api/src/shop/jobs.py": "from shop.main import orders\n",
    ".env": "SECRET_KEY=hunter2-do-not-print\n",
    "node_modules/x/index.js": "app.get('/vendored', h)\n",
}


def make(root, files):
    for name, text in files.items():
        path = Path(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def run(*args):
    """Call main() in this process: starting Python for every scan makes the suite slow."""
    out, err = (io.TextIOWrapper(io.BytesIO(), encoding="utf-8") for _ in range(2))
    code = 0
    with mock.patch.object(sys, "argv", ["scan.py", *map(str, args)]), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            scan.main()
        except SystemExit as stop:
            code = stop.code
    for stream in (out, err):
        stream.seek(0)
    return subprocess.CompletedProcess(args, code, out.read(), err.read())


class ScanTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        make(self.root, FILES)

    def scan(self, *args):
        result = run(self.root, *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_overview(self):
        out = self.scan()
        for expected in ("TypeScript", "Python", "Express", "FastAPI", "SQLAlchemy",
                         "prisma/schema.prisma:1", "User", "orders",
                         "src/routes/login.ts:2", "POST /login", "GET /orders",
                         "jsonwebtoken", "src/auth/session.ts", "src/routes/login.ts:3"):
            self.assertIn(expected, out)
        self.assertNotIn("/vendored", out)

    def test_command_line(self):
        make(self.root, {"src/h\u00e9llo.ts": "// TODO\n"})
        result = subprocess.run([sys.executable, str(SCAN), str(self.root)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("src/h\u00e9llo.ts:1 TODO", result.stdout.decode("utf-8"))

    def test_env_listed_but_never_read(self):
        out = self.scan()
        self.assertIn(".env", out)
        self.assertNotIn("hunter2", out)
        self.assertNotIn("SECRET_KEY", out)

    def test_cycle_reported(self):
        self.assertRegex(self.scan(), r"src/a\.js.*src/b\.js|src/b\.js.*src/a\.js")

    def test_js_impact_direct_indirect_alias_and_multiline(self):
        direct, indirect = self.scan("--impact", "src/db/index.ts").split("Indirect")
        self.assertIn("src/auth/session.ts", direct)
        self.assertNotIn("src/server.ts", direct)
        self.assertIn("src/routes/login.ts", indirect)
        self.assertIn("src/server.ts", indirect)
        self.assertIn("src/auth/session.test.ts (test)", indirect)

    def test_python_impact_relative_and_src_layout(self):
        direct, indirect = self.scan("--impact", "api/src/shop/models.py").split("Indirect")
        self.assertIn("api/src/shop/main.py", direct)
        self.assertIn("api/src/shop/jobs.py", indirect)

    def test_python_impact_when_repo_is_the_package(self):
        package = self.root / "api/src/shop"
        make(package, {"jobs.py": "from shop.main import orders\nimport shop.models\n"})
        out = run(package, "--impact", "main.py", "models.py").stdout
        self.assertIn("- jobs.py", out.split("Indirect")[0])

    def test_impact_survives_cycle(self):
        self.assertIn("src/b.js", self.scan("--impact", "src/a.js"))

    def test_unmapped_language_is_said_not_silent(self):
        make(self.root, {"main.go": "package main\n"})
        self.assertIn("not mapped", self.scan("--impact", "main.go"))

    def test_broken_files_warn_not_crash(self):
        make(self.root, {"package.json": "{oops", "bad.py": "def (:\n"})
        out = self.scan()
        self.assertRegex(out, r"package\.json.*could not be parsed")
        self.assertRegex(out, r"bad\.py.*could not be parsed")

    def test_large_file_reported_as_skipped(self):
        make(self.root, {"big.sql": "x" * 1_100_000})
        self.assertRegex(self.scan(), r"big\.sql.*over 1 MB")

    def test_git_repo_respects_gitignore(self):
        subprocess.run(["git", "init", "-q", self.root], check=True)
        make(self.root, {".gitignore": "ignored.js\nnode_modules\n", "ignored.js": "app.get('/ignored', h)"})
        out = self.scan()
        self.assertNotIn("/ignored", out)
        self.assertIn("POST /login", out)

    def test_missing_python_imports_are_reported(self):
        make(self.root, {"api/src/shop/broken.py": "from .gone import x\nfrom shop import missing\nimport shop.lost\nimport os\n"})
        out = self.scan()
        for spec in (".gone", "shop.lost"):
            self.assertIn(f"api/src/shop/broken.py -> {spec}", out)
        self.assertNotIn("-> os", out)

    def test_python_jose_is_auth(self):
        make(self.root, {"api/requirements.txt": "python-jose[cryptography]==3\n"})
        self.assertIn("dependency: python-jose", self.scan())

    def test_hostile_git_config_does_not_run(self):
        subprocess.run(["git", "init", "-q", self.root], check=True)
        marker = self.root / "pwned"
        hook = self.root / "hook.sh"
        hook.write_text(f"#!/bin/sh\ntouch '{marker.as_posix()}'\n", encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        config = ["git", "-C", self.root, "config", "core.fsmonitor", hook.as_posix().replace(" ", "\\ ")]
        subprocess.run(config, check=True)
        self.scan()
        self.assertFalse(marker.exists())
        subprocess.run(["git", "-C", self.root, "ls-files", "-o"], capture_output=True)
        self.assertTrue(marker.exists(), "the trap itself must work or this test proves nothing")

    def test_bad_inputs_exit_nonzero(self):
        for args in ((self.root / "nope",), (self.root, "--impact", "nope.ts"),
                     (self.root, "--impact", SCAN)):
            result = run(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("error", result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    def test_repo_unchanged(self):
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.root.rglob("*")}
        before = snapshot()
        self.scan()
        self.scan("--impact", "src/db/index.ts")
        self.assertEqual(before, snapshot())


if __name__ == "__main__":
    unittest.main()
