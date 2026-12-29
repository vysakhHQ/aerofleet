"""Repository-contained regression suite for infra/deploy/deploy.sh and EC2 bootstrap.

Stdlib-only (Python 3.13+) and portable across Linux CI runners (ubuntu-latest)
and Windows Git Bash. All external commands are mocked inside isolated temporary
sandboxes; no Docker, PostgreSQL, systemd, Caddy, AWS, or host state is touched.

Run:
    python -m unittest discover -s infra/deploy/tests -v
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEPLOY_SRC = REPO_ROOT / "infra" / "deploy" / "deploy.sh"
USER_DATA_SRC = REPO_ROOT / "infra" / "terraform" / "templates" / "user_data.sh.tftpl"
NGINX_CONF_SRC = REPO_ROOT / "frontend" / "nginx.conf"

EXPECTED_CSP = (
    "default-src 'self'; script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data: https://*.tile.openstreetmap.org; "
    "connect-src 'self' ws: wss:; "
    "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
)
EXPECTED_SECURITY_HEADERS = (
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
    ("Content-Security-Policy-Report-Only", EXPECTED_CSP),
)

SHA_OLD = "1111111111111111111111111111111111111111"
SHA_NEW = "2222222222222222222222222222222222222222"
SHA_ALT = "3333333333333333333333333333333333333333"

FAKE_PG_PASS = "FakePgUnitTestValue_9876543210_AbCd"
FAKE_PEPPER = "FakePepperUnitTest_ABCDEFGHIJKLMNOPQRSTUVWXYZ_01"
FAKE_JWT = "FakeJwtUnitTest_ZYXWVUTSRQPONMLKJIHGFEDCBA_9876"

VALID_ENV = (
    "APP_ENV=production\n"
    "DEBUG=false\n"
    "FRONTEND_BIND=127.0.0.1\n"
    "FRONTEND_PORT=8080\n"
    "POSTGRES_USER=aerofleet\n"
    f"POSTGRES_PASSWORD={FAKE_PG_PASS}\n"
    "POSTGRES_DB=aerofleet\n"
    f"API_KEY_PEPPER={FAKE_PEPPER}\n"
    f"JWT_SECRET_KEY={FAKE_JWT}\n"
    "CORS_ALLOWED_ORIGINS=https://aerofleet.example.com\n"
)

EXPECTED_STAGES = [
    "1-base-packages",
    "2-swapfile",
    "3-ebs-storage",
    "4-docker",
    "5-caddy",
    "6-git-checkout",
    "7-deploy-script",
]

REQUIRED_BOOTSTRAP_MARKERS = [
    "RequiresMountsFor=${DATA_MOUNT}",
    "AssertPathIsMountPoint=${DATA_MOUNT}",
    "RequiresMountsFor=${DATA_MOUNT} /var/lib/caddy",
    "AssertPathIsMountPoint=/var/lib/caddy",
    '"data-root": "${DATA_MOUNT}/docker"',
    "systemctl disable caddy",
    "defaults,nofail,noatime,x-systemd.device-timeout=30s",
    "bind,nofail,x-systemd.requires-mounts-for=${DATA_MOUNT}",
    "DPkg::Lock::Timeout=60 -o Acquire::Retries=3",
    'chown root:root "${APP_ROOT}/deploy.sh"',
    'chmod 0750 "${APP_ROOT}/deploy.sh"',
]


def find_bash() -> str:
    if os.name == "nt":
        for candidate in (
            r"C:\Program Files\Git\bin\bash.exe",
            r"C:\Program Files (x86)\Git\bin\bash.exe",
        ):
            if os.path.exists(candidate):
                return candidate
        raise RuntimeError("Git Bash not found; required to test deploy.sh on Windows.")
    found = shutil.which("bash")
    if not found:
        raise RuntimeError("bash not found in PATH.")
    return found


BASH = find_bash()


def compact_hcl(text: str) -> str:
    """Mirror main.tf's line compaction (strip blank lines, full-line # comments, outer ws)."""
    out: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        trimmed = line.strip()
        if trimmed != "" and (trimmed.startswith("#!") or not trimmed.startswith("#")):
            out.append(trimmed)
    return "\n".join(out)


def to_posix(path: str | Path) -> str:
    s = str(path).replace("\\", "/")
    if os.name == "nt" and len(s) >= 2 and s[1] == ":":
        return "/" + s[0].lower() + s[2:]
    return s


def from_posix(path: str) -> str:
    if os.name == "nt" and re.match(r"^/[a-zA-Z]/", path):
        return f"{path[1].upper()}:{path[2:].replace('/', os.sep)}"
    return path


def write_exec(path: str | Path, text: str) -> None:
    p = Path(path)
    p.write_text(text, encoding="utf-8", newline="\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def read_text_opt(path: str | Path) -> str | None:
    p = Path(path)
    return p.read_text(encoding="utf-8") if p.exists() else None


def status_kv(app_root: Path) -> dict[str, str]:
    txt = read_text_opt(app_root / "deploy.status")
    if not txt:
        return {}
    out: dict[str, str] = {}
    for line in txt.strip().splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    return out


class Sandbox:
    """Isolated temporary directory and mock binary set for one deploy.sh run."""

    def __init__(
        self,
        parent: Path,
        script_text: str,
        *,
        env_text: str | None = VALID_ENV,
        env_perms: str = "600",
        target_sha: str | None = SHA_OLD,
        dirty: bool = False,
        head: str = SHA_OLD,
        detached: bool = True,
        missing_file: str | None = None,
    ) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="sb_", dir=parent))
        self.app_root = self.root / "opt" / "aerofleet"
        self.app_dir = self.app_root / "app"
        self.data_mount = self.root / "mnt" / "data"
        self.caddy_dir = self.root / "var" / "lib" / "caddy"
        self.etc_caddy = self.root / "etc" / "caddy"
        self.mockbin = self.root / "mockbin"
        self.state_dir = self.root / "state"
        self.log_file = self.root / "calls.log"

        for d in (
            self.app_root,
            self.app_dir / ".git",
            self.app_dir / "backend" / "alembic" / "versions",
            self.app_dir / "frontend",
            self.data_mount / "caddy",
            self.data_mount / "backups",
            self.caddy_dir,
            self.etc_caddy,
            self.mockbin,
            self.state_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

        for rel in (
            "docker-compose.yml",
            "docker-compose.prod.yml",
            "backend/Dockerfile",
            "frontend/Dockerfile",
            "backend/alembic.ini",
        ):
            if missing_file == rel:
                continue
            (self.app_dir / rel).write_text("# stub\n", encoding="utf-8", newline="\n")

        (self.etc_caddy / "Caddyfile").write_text(
            "aerofleet.example.com {\n  reverse_proxy 127.0.0.1:8080\n}\n",
            encoding="utf-8",
            newline="\n",
        )
        if env_text is not None:
            (self.app_root / ".env.prod").write_text(env_text, encoding="utf-8", newline="\n")
        if target_sha is not None:
            suffix = "" if target_sha.endswith("\n") else "\n"
            (self.app_root / "target_sha").write_text(
                target_sha + suffix, encoding="utf-8", newline="\n"
            )

        (self.state_dir / "head").write_text(head, encoding="utf-8")
        (self.state_dir / "detached").write_text("1" if detached else "0", encoding="utf-8")
        (self.state_dir / "dirty").write_text("1" if dirty else "0", encoding="utf-8")

        self._write_mocks(env_perms)
        patched = script_text
        patched = patched.replace(
            'APP_ROOT="/opt/aerofleet"', f'APP_ROOT="{to_posix(self.app_root)}"'
        )
        patched = patched.replace(
            'DATA_MOUNT="/mnt/aerofleet-data"', f'DATA_MOUNT="{to_posix(self.data_mount)}"'
        )
        patched = patched.replace(
            'CADDY_STATE_DIR="/var/lib/caddy"', f'CADDY_STATE_DIR="{to_posix(self.caddy_dir)}"'
        )
        patched = patched.replace("/etc/caddy/Caddyfile", f"{to_posix(self.etc_caddy)}/Caddyfile")
        self.script_path = self.root / "deploy_test.sh"
        write_exec(self.script_path, patched + ("" if patched.endswith("\n") else "\n"))

    def _write_mocks(self, env_perms: str) -> None:
        sd = to_posix(self.state_dir)
        lf = to_posix(self.log_file)
        dm = to_posix(self.data_mount)
        cd = to_posix(self.caddy_dir)

        mocks = {
            # Force run_git() onto its non-sudo branch on both Linux CI and Windows.
            "id": "#!/usr/bin/env bash\nexit 1\n",
            "sleep": "#!/usr/bin/env bash\nexit 0\n",
            "install": (
                "#!/usr/bin/env bash\n"
                'while [ "$#" -gt 0 ]; do case "$1" in -d|-o|-g|-m) shift 2 ;; '
                '*) mkdir -p "$1"; shift ;; esac; done\n'
            ),
            "df": (
                "#!/usr/bin/env bash\n"
                'printf "Filesystem 1B-blocks Used Available Use%% Mounted\\n'
                '/dev/nvme1n1 20000000000 1000000 19999000000 1%% /mnt\\n"\n'
            ),
            "mountpoint": (
                "#!/usr/bin/env bash\n"
                f'if [ "$2" = "{dm}" ] && [ "${{MOCK_DATA_UNMOUNTED-0}}" = "1" ]; then exit 1; fi\n'
                f'if [ "$2" = "{cd}" ] && [ "${{MOCK_CADDY_UNMOUNTED-0}}" = "1" ]; then exit 1; fi\n'
                "exit 0\n"
            ),
            "stat": (
                "#!/usr/bin/env bash\n"
                'if [ "$1" = "-c" ] && [ "$2" = "%a" ]; then\n'
                f'  echo "${{MOCK_ENV_PERMS-{env_perms}}}"\n'
                "  exit 0\n"
                "fi\n"
                'if [ "$1" = "-c" ] && [ "$2" = "%d:%i" ]; then\n'
                f'  if [ "$3" = "{cd}" ] && [ "${{MOCK_INODE_MISMATCH-0}}" = "1" ]; then\n'
                '    echo "1:999"\n'
                "  else\n"
                '    echo "1:100"\n'
                "  fi\n"
                "  exit 0\n"
                "fi\n"
                'PATH="${ORIG_PATH}" exec stat "$@"\n'
            ),
            "git": f'''#!/usr/bin/env bash
echo "git $*" >> "{lf}"
args=("$@")
while [ "${{#args[@]}}" -gt 0 ]; do
  case "${{args[0]}}" in
    -c|-C) args=("${{args[@]:2}}") ;;
    *) break ;;
  esac
done
sub="${{args[0]-}}"
case "$sub" in
  status)
    if [ "$(cat "{sd}/dirty")" = "1" ] || {{ [ "${{MOCK_DIRTY_AFTER_CHECKOUT-0}}" = "1" ] && [ -f "{sd}/checked_out" ]; }}; then
      echo " M README.md"
    fi
    exit 0 ;;
  rev-parse)
    if [ "${{args[1]-}}" = "--verify" ]; then
      ref="${{args[2]-}}"
      echo "${{ref%^\\{{commit\\}}}}"
      exit 0
    fi
    if [ "${{args[1]-}}" = "FETCH_HEAD" ]; then
      echo "${{MOCK_FETCH_HEAD-{SHA_NEW}}}"
      exit 0
    fi
    cat "{sd}/head"
    echo
    exit 0 ;;
  symbolic-ref)
    if [ "${{MOCK_SYMBOLIC_AFTER_CHECKOUT-0}}" = "1" ] && [ -f "{sd}/checked_out" ]; then
      echo "refs/heads/main"; exit 0
    fi
    if [ "$(cat "{sd}/detached")" = "1" ]; then exit 1; fi
    echo "refs/heads/main"; exit 0 ;;
  cat-file)
    if [ "${{MOCK_HAS_LOCAL_COMMIT-0}}" = "1" ]; then exit 0; fi
    exit 1 ;;
  fetch)
    if [ "${{MOCK_FETCH_FAIL-0}}" = "1" ]; then exit 128; fi
    exit 0 ;;
  checkout)
    if [ "${{MOCK_CHECKOUT_FAIL-0}}" = "1" ]; then exit 1; fi
    target="${{args[2]-${{args[1]-}}}}"
    printf '%s' "$target" > "{sd}/head"
    printf '1' > "{sd}/detached"
    touch "{sd}/checked_out"
    exit 0 ;;
esac
exit 0
''',
            "docker": f'''#!/usr/bin/env bash
echo "docker $*" >> "{lf}"
if [ "${{1-}}" = "compose" ] && [ "${{2-}}" = "version" ] && [ "${{3-}}" = "--short" ]; then
  if [ "${{MOCK_COMPOSE_MISSING-0}}" = "1" ]; then exit 127; fi
  printf '%s\\n' "${{MOCK_COMPOSE_VERSION-2.24.4}}"
  exit 0
fi
shift
while [ "$#" -gt 0 ]; do
  case "$1" in
    --env-file|-f) shift 2 ;;
    *) break ;;
  esac
done
sub="${{1-}}"
shift || true
case "$sub" in
  build)
    [ "${{MOCK_BUILD_FAIL-0}}" = "1" ] && exit 1
    exit 0 ;;
  up)
    if [[ " $* " == *" db "* ]]; then
      [ "${{MOCK_DB_UP_FAIL-0}}" = "1" ] && exit 1
    fi
    if [[ " $* " == *" backend "* ]]; then
      [ "${{MOCK_UP_FAIL-0}}" = "1" ] && exit 1
    fi
    exit 0 ;;
  stop)
    [ "${{MOCK_STOP_FAIL-0}}" = "1" ] && exit 1
    exit 0 ;;
  logs|ps) exit 0 ;;
  exec)
    cmd_str="$*"
    if [[ "$cmd_str" == *"to_regclass"* ]]; then
      [ "${{MOCK_DB_QUERY_FAIL-0}}" = "1" ] && exit 1
      echo "${{MOCK_HAS_ALEMBIC_TBL-t}}"
      exit 0
    fi
    if [[ "$cmd_str" == *"SELECT version_num"* ]]; then
      [ "${{MOCK_DB_REV_FAIL-0}}" = "1" ] && exit 1
      if [ -n "${{MOCK_DB_REVS-0001_init}}" ]; then
        printf '%b\\n' "${{MOCK_DB_REVS-0001_init}}"
      fi
      exit 0
    fi
    if [[ "$cmd_str" == *"pg_database_size"* ]]; then
      echo "${{MOCK_DB_SIZE-1048576}}"
      exit 0
    fi
    if [[ "$cmd_str" == *"pg_dump"* ]]; then
      if [ "${{MOCK_PGDUMP_SIGTERM-0}}" = "1" ]; then
        printf 'PGDMP_PARTIAL'
        kill -TERM "$PPID"
        PATH="${{ORIG_PATH}}" sleep 0.5
        exit 0
      fi
      [ "${{MOCK_PGDUMP_FAIL-0}}" = "1" ] && exit 1
      [ "${{MOCK_PGDUMP_EMPTY-0}}" = "1" ] && exit 0
      printf 'PGDMP_CUSTOM_FAKE_ARCHIVE'
      exit 0
    fi
    if [[ "$cmd_str" == *"pg_restore --list"* ]]; then
      cat >/dev/null
      [ "${{MOCK_PGRESTORE_FAIL-0}}" = "1" ] && exit 1
      echo "Format: CUSTOM"
      echo "123; 0 0 TABLE public alembic_version aerofleet"
      exit 0
    fi
    exit 0 ;;
  run)
    if [[ " $* " == *"--entrypoint python"* ]]; then
      [ "${{MOCK_TARGET_INFO_FAIL-0}}" = "1" ] && exit 1
      echo "HEADS=${{MOCK_TARGET_HEADS-0002_next}}"
      echo "REVS=${{MOCK_TARGET_REVS-0001_init,0002_next}}"
      exit 0
    fi
    if [[ " $* " == *" migrate"* ]]; then
      [ "${{MOCK_MIGRATE_FAIL-0}}" = "1" ] && exit 1
      exit 0
    fi
    exit 0 ;;
esac
exit 0
''',
            "curl": (
                "#!/usr/bin/env bash\n"
                f'echo "curl $*" >> "{lf}"\n'
                'if [[ "$*" == *"169.254.169.254"* ]]; then exit 1; fi\n'
                'if [ "${MOCK_HEALTH_FAIL-0}" = "1" ]; then exit 22; fi\n'
                'echo \'{"status":"ok"}\'\n'
                "exit 0\n"
            ),
            "caddy": (
                "#!/usr/bin/env bash\n"
                f'echo "caddy $*" >> "{lf}"\n'
                '[ "${MOCK_CADDY_VALIDATE_FAIL-0}" = "1" ] && exit 1\n'
                "exit 0\n"
            ),
            "systemctl": f'''#!/usr/bin/env bash
echo "systemctl $*" >> "{lf}"
case "${{1-}}" in
  enable) [ "${{MOCK_CADDY_ENABLE_FAIL-0}}" = "1" ] && exit 1; exit 0 ;;
  is-active)
    if [ "${{MOCK_CADDY_WAS_ACTIVE-0}}" = "1" ] && [ ! -f "{sd}/caddy_started" ]; then
      if [ "${{MOCK_CADDY_INACTIVE_AFTER-0}}" = "1" ] && [ -f "{sd}/caddy_reloaded" ]; then exit 3; fi
      exit 0
    fi
    if [ -f "{sd}/caddy_started" ]; then
      [ "${{MOCK_CADDY_INACTIVE_AFTER-0}}" = "1" ] && exit 3
      exit 0
    fi
    exit 3 ;;
  start)
    [ "${{MOCK_CADDY_START_FAIL-0}}" = "1" ] && exit 1
    touch "{sd}/caddy_started"
    exit 0 ;;
  reload)
    [ "${{MOCK_CADDY_RELOAD_FAIL-0}}" = "1" ] && exit 1
    touch "{sd}/caddy_reloaded"
    exit 0 ;;
  status) exit 0 ;;
esac
exit 0
''',
            "journalctl": "#!/usr/bin/env bash\nexit 0\n",
            "getent": "#!/usr/bin/env bash\nexit 2\n",
            "sha256sum": (
                "#!/usr/bin/env bash\n"
                f'echo "sha256sum $*" >> "{lf}"\n'
                'if [ "${1-}" = "-c" ]; then\n'
                "  cat >/dev/null\n"
                '  [ "${MOCK_SHA_VERIFY_FAIL-0}" = "1" ] && exit 1\n'
                "  exit 0\n"
                "fi\n"
                '[ "${MOCK_SHA_GEN_FAIL-0}" = "1" ] && exit 1\n'
                'PATH="${ORIG_PATH}" exec sha256sum "$@"\n'
            ),
            "ln": (
                "#!/usr/bin/env bash\n"
                f'echo "ln $*" >> "{lf}"\n'
                'src="$1"; dst="$2"\n'
                'if [[ "$dst" == *.sha256 ]]; then\n'
                '  if [ "${MOCK_LN_CKSUM_FAIL-0}" = "1" ]; then exit 1; fi\n'
                '  if [ "${MOCK_LN_CKSUM_SIGTERM-0}" = "1" ]; then\n'
                '    cp "$src" "$dst"\n'
                '    kill -TERM "$PPID"\n'
                '    PATH="${ORIG_PATH}" sleep 0.2\n'
                "    exit 0\n"
                "  fi\n"
                "else\n"
                '  if [ "${MOCK_LN_DUMP_FAIL-0}" = "1" ]; then exit 1; fi\n'
                '  if [ "${MOCK_LN_DUMP_SIGTERM-0}" = "1" ]; then\n'
                '    cp "$src" "$dst"\n'
                '    kill -TERM "$PPID"\n'
                '    PATH="${ORIG_PATH}" sleep 0.2\n'
                "    exit 0\n"
                "  fi\n"
                "fi\n"
                'PATH="${ORIG_PATH}" exec ln "$@"\n'
            ),
            "rm": (
                "#!/usr/bin/env bash\n"
                f'echo "rm $*" >> "{lf}"\n'
                'if [ "${MOCK_RM_FAIL-0}" = "1" ] && [[ "$*" == *.tmp* ]]; then exit 1; fi\n'
                'PATH="${ORIG_PATH}" exec rm "$@"\n'
            ),
            "mktemp": (
                "#!/usr/bin/env bash\n"
                'if [ "${MOCK_MKTEMP_TARGET_FAIL-0}" = "1" ] '
                '&& [[ "${1-}" == *".target_sha."* ]]; then exit 1; fi\n'
                'PATH="${ORIG_PATH}" exec mktemp "$@"\n'
            ),
        }
        for name, body in mocks.items():
            write_exec(self.mockbin / name, body)

    def run(
        self, args: list[str], env_over: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        for k in list(env):
            if k.startswith("MOCK_"):
                del env[k]
        env["MSYS2_ARG_CONV_EXCL"] = "*"
        if env_over:
            env.update(env_over)
        cmd = [
            BASH,
            "-c",
            'export ORIG_PATH="$PATH"; export PATH="$1:$PATH"; shift; exec bash "$@"',
            "_",
            to_posix(self.mockbin),
            to_posix(self.script_path),
            *args,
        ]
        return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=30)

    def calls(self) -> str:
        return read_text_opt(self.log_file) or ""

    def assert_no_secrets(self, res: subprocess.CompletedProcess[str], label: str) -> None:
        status_text = read_text_opt(self.app_root / "deploy.status") or ""
        combined = f"{res.stdout}\n{res.stderr}\n{status_text}"
        for secret in (FAKE_PG_PASS, FAKE_PEPPER, FAKE_JWT):
            if secret in combined:
                raise AssertionError(f"[{label}] secret value leaked into output or deploy.status")


class DeployScriptRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = Path(tempfile.mkdtemp(prefix="af_deploy_tests_"))
        cls.deploy_raw = DEPLOY_SRC.read_text(encoding="utf-8")
        cls.user_data_raw = USER_DATA_SRC.read_text(encoding="utf-8")
        cls.deploy_compact = compact_hcl(cls.deploy_raw)
        ext_boot = os.environ.get("AEROFLEET_RENDERED_BOOTSTRAP")
        if ext_boot:
            cls.user_data_compact = Path(ext_boot).read_text(encoding="utf-8")
        else:
            rendered = cls.user_data_raw.replace("${deploy_sh}", cls.deploy_compact).replace(
                "$${", "${"
            )
            cls.user_data_compact = compact_hcl(rendered)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _run_parallel(self, items: list[tuple[str, object]]) -> None:
        def _exec(item: tuple[str, object]) -> tuple[str, str | None]:
            label, fn = item
            try:
                fn()  # type: ignore[operator]
                return label, None
            except Exception as exc:  # noqa: BLE001
                return label, f"{type(exc).__name__}: {exc}"

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            failures = [(lbl, err) for lbl, err in pool.map(_exec, items) if err]
        if failures:
            details = "\n".join(f"  - {lbl}: {err}" for lbl, err in failures)
            self.fail(f"{len(failures)} sub-check(s) failed:\n{details}")

    def test_syntax_and_embedding(self) -> None:
        self.assertNotIn("$${", self.deploy_raw)
        self.assertNotIn("$${", self.deploy_compact)

        dc = self._tmp / "deploy_compact.sh"
        uc = self._tmp / "user_data_compact.sh"
        write_exec(dc, self.deploy_compact + "\n")
        write_exec(uc, self.user_data_compact + "\n")

        for label, path in (
            ("standalone deploy.sh", DEPLOY_SRC),
            ("compacted deploy.sh", dc),
            ("compacted bootstrap", uc),
        ):
            res = subprocess.run([BASH, "-n", str(path)], capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, f"{label} syntax error: {res.stderr}")

        match = re.search(
            r"cat > \"\$\{APP_ROOT\}/deploy\.sh\" <<'EOF'\n(.*?)\nEOF\n",
            self.user_data_compact,
            re.S,
        )
        self.assertIsNotNone(match, "embedded deploy.sh heredoc missing from bootstrap")
        embedded = match.group(1)  # type: ignore[union-attr]
        self.assertEqual(embedded, self.deploy_compact)
        self.assertNotIn("$${", embedded)

    def test_bootstrap_ordering_markers_and_root_disk_guard(self) -> None:
        stages = re.findall(r'record_stage "([^"]+)"', self.user_data_compact)
        self.assertEqual(stages, EXPECTED_STAGES)
        for marker in REQUIRED_BOOTSTRAP_MARKERS:
            self.assertIn(marker, self.user_data_compact)

        m_die = re.search(r"die\(\)\s*\{[^}]+\}", self.user_data_compact)
        m_fn = re.search(r"check_not_root_disk\(\)\s*\{.*?\n\}", self.user_data_compact, re.S)
        self.assertIsNotNone(m_die)
        self.assertIsNotNone(m_fn)
        harness = (
            f"set -euo pipefail\n{m_die.group(0)}\n{m_fn.group(0)}\n"  # type: ignore[union-attr]
            'check_not_root_disk "$1"\n'
        )
        hp = self._tmp / "cnrd.sh"
        mb = self._tmp / "cnrd_mock"
        mb.mkdir(parents=True, exist_ok=True)
        write_exec(hp, harness)
        write_exec(
            mb / "findmnt",
            '#!/usr/bin/env bash\n[ "${M_FM_FAIL-0}" = "1" ] && exit 1; '
            'printf "%s" "${M_ROOT-/dev/nvme0n1p1}"\n',
        )
        write_exec(
            mb / "readlink",
            '#!/usr/bin/env bash\n[ "${M_RL_FAIL-0}" = "1" ] && exit 1; '
            'case "$2" in /dev/by-id-root) echo /dev/nvme0n1;; '
            '/dev/by-id-rootp) echo /dev/nvme0n1p1;; '
            '/dev/by-id-data) echo /dev/nvme1n1;; *) echo "$2";; esac\n',
        )
        write_exec(
            mb / "lsblk",
            '#!/usr/bin/env bash\n[ "${M_LS_FAIL-0}" = "1" ] && exit 1; '
            'col="$3"; dev="$4"; if [ "$col" = "PKNAME" ]; then '
            '[ "$dev" = "/dev/nvme0n1p1" ] && echo nvme0n1 || echo ""; '
            'else [ "$dev" = "/dev/nvme0n1p1" ] && echo part || echo disk; fi\n',
        )

        def run_cnrd(candidate: str, env_over: dict[str, str]) -> subprocess.CompletedProcess[str]:
            env = os.environ.copy()
            env["MSYS2_ARG_CONV_EXCL"] = "*"
            env.update(env_over)
            return subprocess.run(
                [
                    BASH,
                    "-c",
                    'export PATH="$1:$PATH"; shift; exec bash "$@"',
                    "_",
                    to_posix(mb),
                    to_posix(hp),
                    candidate,
                ],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )

        cases = [
            ("/dev/nvme1n1", {"M_FM_FAIL": "1"}, False, "findmnt / failed"),
            ("/dev/nvme1n1", {"M_ROOT": ""}, False, "findmnt / empty"),
            ("/dev/nvme1n1", {"M_RL_FAIL": "1"}, False, "readlink failed"),
            ("/dev/nvme1n1", {"M_LS_FAIL": "1"}, False, "lsblk PKNAME failed"),
            ("/dev/by-id-root", {}, False, "Refusing root disk"),
            ("/dev/by-id-rootp", {}, False, "Refusing root fs device"),
            ("/dev/by-id-data", {}, True, ""),
        ]
        for cand, ev, expect_ok, expected_err in cases:
            res = run_cnrd(cand, ev)
            if expect_ok:
                self.assertEqual(res.returncode, 0, res.stderr)
            else:
                self.assertNotEqual(res.returncode, 0, f"expected rejection for {cand} {ev}")
                self.assertIn(expected_err, res.stderr)

    def test_compose_semver_enforcement(self) -> None:
        pass_vers = [
            "2.24.4", "v2.24.4", "2.24.4+build.1", "v2.24.4+ubuntu1",
            "2.24.5-rc.1", "v5.8.1", "5.8.1",
        ]
        fail_vers = [
            "2.24.4-rc.1", "v2.24.4-rc.1", "2.24.4-alpha", "2.24.4-beta.1+build.2",
            "2.24.4-", "2.24.4+", "v2.24.3", "2.23.9", "1.29.2", "compose-dev", "",
        ]
        items: list[tuple[str, object]] = []
        for ver in pass_vers:
            def _pass(v: str = ver) -> None:
                sb = Sandbox(self._tmp, self.deploy_compact)
                res = sb.run(["--sha", SHA_NEW], {"MOCK_COMPOSE_VERSION": v})
                assert res.returncode == 0, f"{v}: {res.stderr}"
                sb.assert_no_secrets(res, f"semver_pass_{v}")
            items.append((f"pass[{ver}]", _pass))
        for ver in fail_vers:
            def _fail(v: str = ver) -> None:
                sb = Sandbox(self._tmp, self.deploy_compact)
                res = sb.run(["--sha", SHA_NEW], {"MOCK_COMPOSE_VERSION": v})
                assert res.returncode != 0, f"{v} unexpectedly passed"
                st = status_kv(sb.app_root)
                assert st.get("status") == "failed" and st.get("stage") == "validation", st
                assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD
                assert "docker compose --env-file" not in sb.calls()
                sb.assert_no_secrets(res, f"semver_fail_{v}")
            items.append((f"fail[{ver}]", _fail))

        def _missing() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_COMPOSE_MISSING": "1"})
            assert res.returncode != 0 and status_kv(sb.app_root).get("status") == "failed"
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD
        items.append(("fail[missing]", _missing))
        self._run_parallel(items)

    def test_deploy_lifecycle_and_rollback(self) -> None:
        def _happy_init_db() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_HAS_ALEMBIC_TBL": "f"})
            assert res.returncode == 0, res.stderr
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_NEW
            st = status_kv(sb.app_root)
            assert st["status"] == "complete" and st["migrations_run"] == "1", st
            bf = Path(from_posix(st["backup_file"]))
            assert bf.name.endswith(".dump") and bf.exists() and Path(f"{bf}.sha256").exists()
            calls = sb.calls()
            assert "stop frontend backend" in calls
            assert "run --rm --no-deps migrate" in calls
            assert "up -d --no-build --no-deps --remove-orphans backend frontend" in calls
            sb.assert_no_secrets(res, "happy_init_db")

        def _at_head_skips() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_DB_REVS": "0002_next"})
            assert res.returncode == 0, res.stderr
            st = status_kv(sb.app_root)
            assert st["migrations_run"] == "0" and st["backup_file"] == "none", st
            assert "stop frontend backend" not in sb.calls()
            assert "run --rm --no-deps migrate" not in sb.calls()

        def _behind_head_migrates() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_DB_REVS": "0001_init"})
            assert res.returncode == 0, res.stderr
            assert status_kv(sb.app_root)["migrations_run"] == "1"
            assert os.listdir(sb.data_mount / "backups")

        def _multi_head() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_TARGET_HEADS": "0002_a,0002_b"})
            assert res.returncode != 0 and status_kv(sb.app_root)["stage"] == "migration-check"
            assert "stop frontend backend" not in sb.calls()
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD

        def _unknown_rev() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_DB_REVS": "9999_future"})
            assert res.returncode != 0 and status_kv(sb.app_root)["stage"] == "migration-check"
            assert "stop frontend backend" not in sb.calls()
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD

        def _rollback() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact, head=SHA_NEW, target_sha=SHA_NEW)
            assert sb.run(["--sha", SHA_OLD, "--rollback-code-only"]).returncode != 0
            assert sb.run(["--sha", SHA_OLD, "--confirm-schema-compatible"]).returncode != 0
            assert sb.run(["--rollback-code-only", "--confirm-schema-compatible"]).returncode != 0
            assert (
                sb.run(
                    ["--sha", SHA_OLD, "--rollback-code-only", "--confirm-schema-compatible"],
                    {"MOCK_HAS_ALEMBIC_TBL": "f"},
                ).returncode
                != 0
            )
            res = sb.run(
                ["--sha", SHA_OLD, "--rollback-code-only", "--confirm-schema-compatible"],
                {"MOCK_DB_REVS": "9999_future", "MOCK_FETCH_HEAD": SHA_OLD},
            )
            assert res.returncode == 0, res.stderr
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD
            assert "migrate" not in sb.calls().replace("build migrate backend frontend", "")
            assert "up -d --no-build --no-deps --remove-orphans backend frontend" in sb.calls()

        def _build_fail() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_BUILD_FAIL": "1"})
            assert res.returncode != 0 and status_kv(sb.app_root)["stage"] == "build"
            assert "stop frontend backend" not in sb.calls()
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD

        def _mig_fail() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_MIGRATE_FAIL": "1"})
            assert res.returncode != 0
            st = status_kv(sb.app_root)
            assert st["stage"] == "migration" and st["migrations_run"] == "1"
            assert Path(from_posix(st["backup_file"])).exists()
            assert "up -d --no-build --no-deps --remove-orphans backend frontend" not in sb.calls()
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD
            sb.assert_no_secrets(res, "mig_fail")

        def _health_fail() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_HEALTH_FAIL": "1", "MOCK_DB_REVS": "0002_next"})
            assert res.returncode != 0 and status_kv(sb.app_root)["stage"] == "health-checks"
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD

        def _mktemp_sha_fail() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(
                ["--sha", SHA_NEW],
                {"MOCK_DB_REVS": "0002_next", "MOCK_MKTEMP_TARGET_FAIL": "1"},
            )
            assert res.returncode != 0 and status_kv(sb.app_root)["stage"] == "target-sha-update"
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD

        items: list[tuple[str, object]] = [
            ("happy_init_db", _happy_init_db),
            ("at_head_skips", _at_head_skips),
            ("behind_head_migrates", _behind_head_migrates),
            ("multi_head", _multi_head),
            ("unknown_rev", _unknown_rev),
            ("rollback", _rollback),
            ("build_fail", _build_fail),
            ("mig_fail", _mig_fail),
            ("health_fail", _health_fail),
            ("mktemp_sha_fail", _mktemp_sha_fail),
        ]
        for label, env_over in (
            ("caddy_validate_fail", {"MOCK_CADDY_VALIDATE_FAIL": "1"}),
            ("caddy_enable_fail", {"MOCK_CADDY_ENABLE_FAIL": "1"}),
            ("caddy_start_fail", {"MOCK_CADDY_START_FAIL": "1"}),
            ("caddy_reload_fail", {"MOCK_CADDY_WAS_ACTIVE": "1", "MOCK_CADDY_RELOAD_FAIL": "1"}),
            ("caddy_inactive_after", {"MOCK_CADDY_INACTIVE_AFTER": "1"}),
        ):
            def _caddy(ev: dict[str, str] = env_over) -> None:
                sb = Sandbox(self._tmp, self.deploy_compact)
                merged = {"MOCK_DB_REVS": "0002_next", **ev}
                res = sb.run(["--sha", SHA_NEW], merged)
                assert res.returncode != 0 and status_kv(sb.app_root)["stage"] == "caddy-activation"
                assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD
            items.append((label, _caddy))

        self._run_parallel(items)

    def test_backup_safety_and_signal_cleanup(self) -> None:
        def _sha_gen_fail() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_SHA_GEN_FAIL": "1"})
            assert res.returncode != 0 and status_kv(sb.app_root)["stage"] == "backup"
            assert os.listdir(sb.data_mount / "backups") == []
            assert status_kv(sb.app_root)["backup_file"] == "none"

        def _readback_mismatch() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            write_exec(
                sb.mockbin / "chmod",
                "#!/usr/bin/env bash\n"
                'if [[ "$2" == *.sha256.*.tmp ]]; then\n'
                "  printf 'deadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeefdeadbeef  "
                "wrong_name.dump\\n' > \"$2\"\n"
                "fi\n"
                'PATH="${ORIG_PATH}" exec chmod "$@"\n',
            )
            res = sb.run(["--sha", SHA_NEW])
            assert res.returncode != 0 and status_kv(sb.app_root)["stage"] == "backup"
            assert "Temp checksum readback mismatch" in res.stderr, res.stderr
            assert os.listdir(sb.data_mount / "backups") == []
            assert status_kv(sb.app_root)["backup_file"] == "none"

        def _sha_verify_fail() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_SHA_VERIFY_FAIL": "1"})
            assert res.returncode != 0 and status_kv(sb.app_root)["stage"] == "backup"
            assert os.listdir(sb.data_mount / "backups") == []

        def _ln_dump_fail() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_LN_DUMP_FAIL": "1"})
            assert res.returncode != 0 and status_kv(sb.app_root)["stage"] == "backup"
            assert os.listdir(sb.data_mount / "backups") == []

        def _ln_cksum_fail() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_LN_CKSUM_FAIL": "1"})
            assert res.returncode != 0 and status_kv(sb.app_root)["stage"] == "backup"
            assert os.listdir(sb.data_mount / "backups") == []
            assert status_kv(sb.app_root)["backup_file"] == "none"

        def _rm_fail_warn() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_SHA_VERIFY_FAIL": "1", "MOCK_RM_FAIL": "1"})
            assert res.returncode != 0
            assert "WARNING: Failed to remove incomplete backup artifact:" in res.stderr

        def _collision() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            write_exec(sb.mockbin / "date", '#!/usr/bin/env bash\necho "20261229T120000Z"\n')
            bdir = sb.data_mount / "backups"
            existing = bdir / f"aerofleet_premig_20261229T120000Z_{SHA_NEW[:12]}.dump"
            existing.write_text("OLD_VALID_DUMP", encoding="utf-8")
            Path(f"{existing}.sha256").write_text("OLD_VALID_CKSUM", encoding="utf-8")
            res = sb.run(["--sha", SHA_NEW], {"MOCK_LN_CKSUM_FAIL": "1"})
            assert res.returncode != 0
            assert sorted(os.listdir(bdir)) == sorted([existing.name, f"{existing.name}.sha256"])
            assert existing.read_text(encoding="utf-8") == "OLD_VALID_DUMP"

        items: list[tuple[str, object]] = [
            ("sha_gen_fail", _sha_gen_fail),
            ("readback_mismatch", _readback_mismatch),
            ("sha_verify_fail", _sha_verify_fail),
            ("ln_dump_fail", _ln_dump_fail),
            ("ln_cksum_fail", _ln_cksum_fail),
            ("rm_fail_warn", _rm_fail_warn),
            ("collision", _collision),
        ]
        for label, env_over in (
            ("sigterm_dump_ln", {"MOCK_LN_DUMP_SIGTERM": "1"}),
            ("sigterm_cksum_ln", {"MOCK_LN_CKSUM_SIGTERM": "1"}),
            ("sigterm_pgdump", {"MOCK_PGDUMP_SIGTERM": "1"}),
        ):
            def _sig(ev: dict[str, str] = env_over) -> None:
                sb = Sandbox(self._tmp, self.deploy_compact)
                keep = sb.data_mount / "backups" / "preexisting.dump"
                keep.write_text("KEEP", encoding="utf-8")
                res = sb.run(["--sha", SHA_NEW], ev)
                assert res.returncode == 143, f"rc={res.returncode} err={res.stderr}"
                st = status_kv(sb.app_root)
                assert st["status"] == "interrupted" and st["backup_file"] == "none", st
                assert os.listdir(sb.data_mount / "backups") == ["preexisting.dump"]
                assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD
            items.append((label, _sig))

        self._run_parallel(items)

    def test_backup_retention(self) -> None:
        def write_valid_pair(bdir: Path, name: str, payload: bytes) -> tuple[Path, Path]:
            dump_p = bdir / name
            ck_p = bdir / f"{name}.sha256"
            dump_p.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()
            ck_p.write_text(f"{digest}  {name}\n", encoding="utf-8", newline="\n")
            return dump_p, ck_p

        def use_real_sha256(sb: Sandbox) -> None:
            write_exec(
                sb.mockbin / "sha256sum",
                '#!/usr/bin/env bash\nPATH="${ORIG_PATH}" exec sha256sum "$@"\n',
            )

        def seed_prior_pairs(bdir: Path) -> list[str]:
            names = [
                f"aerofleet_premig_2026010{d}T120000Z_{SHA_OLD[:12]}.dump"
                for d in range(1, 8)
            ]
            # Insert one collision-suffixed valid pair between day 3 and day 4.
            names.append(f"aerofleet_premig_20260103T120000Z_9999_{SHA_OLD[:12]}.dump")
            for idx, nm in enumerate(names):
                write_valid_pair(bdir, nm, f"VALID_DUMP_{idx}".encode("ascii"))
            return sorted(names, reverse=True)

        def _retains_newest_5_plus_current_and_preserves_other_files() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            use_real_sha256(sb)
            bdir = sb.data_mount / "backups"
            prior_desc = seed_prior_pairs(bdir)
            keep_prior = prior_desc[:5]
            drop_prior = prior_desc[5:]

            # Manual, unrelated, and incomplete/invalid files that must never be pruned.
            kept_special: list[str] = []
            manual_d, manual_c = write_valid_pair(
                bdir, f"aerofleet_20250101T000000Z_{SHA_OLD[:12]}.dump", b"MANUAL"
            )
            kept_special += [manual_d.name, manual_c.name]
            unrel = bdir / "preexisting.dump"
            unrel.write_text("KEEP", encoding="utf-8")
            kept_special.append(unrel.name)
            bad_name_d, bad_name_c = write_valid_pair(
                bdir, "aerofleet_premig_manual_note.dump", b"BADNAME"
            )
            kept_special += [bad_name_d.name, bad_name_c.name]
            missing_ck = bdir / f"aerofleet_premig_20250102T000000Z_{SHA_OLD[:12]}.dump"
            missing_ck.write_bytes(b"NO_SIDECAR")
            kept_special.append(missing_ck.name)
            empty_d = bdir / f"aerofleet_premig_20250103T000000Z_{SHA_OLD[:12]}.dump"
            empty_d.write_bytes(b"")
            empty_ck = bdir / f"{empty_d.name}.sha256"
            empty_ck.write_text(f"{'a' * 64}  {empty_d.name}\n", encoding="utf-8")
            kept_special += [empty_d.name, empty_ck.name]
            bad_fmt_d = bdir / f"aerofleet_premig_20250104T000000Z_{SHA_OLD[:12]}.dump"
            bad_fmt_d.write_bytes(b"BAD_FMT")
            bad_fmt_ck = bdir / f"{bad_fmt_d.name}.sha256"
            bad_fmt_ck.write_text("not-a-valid-sha256-line\n", encoding="utf-8")
            kept_special += [bad_fmt_d.name, bad_fmt_ck.name]
            corrupt_d, corrupt_c = write_valid_pair(
                bdir, f"aerofleet_premig_20250105T000000Z_{SHA_OLD[:12]}.dump", b"GOOD"
            )
            corrupt_d.write_bytes(b"TAMPERED")
            kept_special += [corrupt_d.name, corrupt_c.name]

            res = sb.run(["--sha", SHA_NEW], {"MOCK_DB_REVS": "0001_init"})
            assert res.returncode == 0, res.stderr
            st = status_kv(sb.app_root)
            assert st["status"] == "complete" and st["migrations_run"] == "1", st
            cur_name = Path(from_posix(st["backup_file"])).name
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_NEW

            remaining = set(os.listdir(bdir))
            expected_present = {cur_name, f"{cur_name}.sha256", *kept_special}
            for nm in keep_prior:
                expected_present.update((nm, f"{nm}.sha256"))
            assert remaining == expected_present, (
                f"mismatch: extra={sorted(remaining - expected_present)} "
                f"missing={sorted(expected_present - remaining)}"
            )
            for nm in drop_prior:
                assert nm not in remaining and f"{nm}.sha256" not in remaining
            sb.assert_no_secrets(res, "retains_newest_5_plus_current")

        def _no_prune_when_no_migrations() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            use_real_sha256(sb)
            bdir = sb.data_mount / "backups"
            prior_desc = seed_prior_pairs(bdir)
            before = sorted(os.listdir(bdir))
            res = sb.run(["--sha", SHA_NEW], {"MOCK_DB_REVS": "0002_next"})
            assert res.returncode == 0, res.stderr
            assert status_kv(sb.app_root)["migrations_run"] == "0"
            assert sorted(os.listdir(bdir)) == before
            assert len(prior_desc) == 8

        def _no_prune_on_failed_stage(stage: str, env_over: dict[str, str]) -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            use_real_sha256(sb)
            bdir = sb.data_mount / "backups"
            prior_desc = seed_prior_pairs(bdir)
            res = sb.run(["--sha", SHA_NEW], {"MOCK_DB_REVS": "0001_init", **env_over})
            assert res.returncode != 0, f"{stage} unexpectedly passed"
            assert status_kv(sb.app_root)["stage"] == stage, status_kv(sb.app_root)
            remaining = set(os.listdir(bdir))
            for nm in prior_desc:
                assert nm in remaining and f"{nm}.sha256" in remaining, f"{stage} pruned {nm}"

        def _rm_error_is_non_fatal_and_preserves_sidecar_for_undeleted_dump() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact)
            use_real_sha256(sb)
            bdir = sb.data_mount / "backups"
            prior_desc = seed_prior_pairs(bdir)
            oldest = prior_desc[-1]
            second_oldest = prior_desc[-2]
            write_exec(
                sb.mockbin / "rm",
                "#!/usr/bin/env bash\n"
                f'if [[ "$*" == *"{oldest}" ]] && [[ "$*" != *.sha256 ]]; then exit 1; fi\n'
                'PATH="${ORIG_PATH}" exec rm "$@"\n',
            )
            res = sb.run(["--sha", SHA_NEW], {"MOCK_DB_REVS": "0001_init"})
            assert res.returncode == 0, res.stderr
            assert "WARNING: Failed to prune old backup:" in res.stderr, res.stderr
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_NEW
            assert status_kv(sb.app_root)["status"] == "complete"
            remaining = set(os.listdir(bdir))
            # Failed dump removal keeps its matching sidecar intact; other stale pairs still prune.
            assert oldest in remaining and f"{oldest}.sha256" in remaining
            assert second_oldest not in remaining and f"{second_oldest}.sha256" not in remaining

        items: list[tuple[str, object]] = [
            ("retains_5_plus_current_and_preserves_other", _retains_newest_5_plus_current_and_preserves_other_files),
            ("no_prune_when_no_migrations", _no_prune_when_no_migrations),
            ("rm_error_non_fatal", _rm_error_is_non_fatal_and_preserves_sidecar_for_undeleted_dump),
        ]
        for label, stage, env_over in (
            ("fail_backup", "backup", {"MOCK_PGDUMP_FAIL": "1"}),
            ("fail_stop_app", "stop-app", {"MOCK_STOP_FAIL": "1"}),
            ("fail_migration", "migration", {"MOCK_MIGRATE_FAIL": "1"}),
            ("fail_startup", "startup", {"MOCK_UP_FAIL": "1"}),
            ("fail_health", "health-checks", {"MOCK_HEALTH_FAIL": "1"}),
            ("fail_caddy", "caddy-activation", {"MOCK_CADDY_START_FAIL": "1"}),
            ("fail_target_sha", "target-sha-update", {"MOCK_MKTEMP_TARGET_FAIL": "1"}),
        ):
            items.append((label, lambda s=stage, e=env_over: _no_prune_on_failed_stage(s, e)))

        self._run_parallel(items)

    def test_http_security_config(self) -> None:
        def extract_block(src: str, start_idx: int) -> str:
            depth = 0
            for pos in range(start_idx, len(src)):
                if src[pos] == "{":
                    depth += 1
                elif src[pos] == "}":
                    depth -= 1
                    if depth == 0:
                        return src[start_idx + 1 : pos]
            raise AssertionError("unbalanced braces in config")

        # 1. Caddyfile embedded in rendered bootstrap
        m_caddy = re.search(
            r"cat > /etc/caddy/Caddyfile <<EOF\n(.*?)\nEOF\n",
            self.user_data_compact,
            re.S,
        )
        self.assertIsNotNone(m_caddy, "Caddyfile heredoc missing from rendered bootstrap")
        caddy = m_caddy.group(1)  # type: ignore[union-attr]
        self.assertIn("request_body {", caddy)
        self.assertIn("max_size 1MB", caddy)
        self.assertIn("(sec_headers) {", caddy)
        self.assertIn("import sec_headers", caddy)
        m_err = re.search(r"handle_errors\s*\{", caddy)
        self.assertIsNotNone(m_err, "handle_errors block missing from Caddyfile")
        err_body = extract_block(caddy, m_err.end() - 1)  # type: ignore[union-attr]
        self.assertIn("import sec_headers", err_body)
        self.assertIn('respond "{err.status_code} {err.status_text}" {err.status_code}', err_body)
        self.assertIn('Strict-Transport-Security "max-age=31536000; includeSubDomains"', caddy)
        self.assertIn("-Server", caddy)
        self.assertNotIn("rate_limit", caddy)
        for hdr, val in EXPECTED_SECURITY_HEADERS:
            self.assertEqual(caddy.count(f'{hdr} "{val}"'), 1)

        # 2. Production Nginx config (body limit, header inheritance, exact CSP)
        nginx = NGINX_CONF_SRC.read_text(encoding="utf-8")
        self.assertNotIn("limit_req", nginx)
        self.assertRegex(nginx, r"(?m)^\s*client_max_body_size\s+1m;")

        srv_m = re.search(r"(?m)^server\s*\{", nginx)
        self.assertIsNotNone(srv_m)
        srv_body = extract_block(nginx, srv_m.end() - 1)  # type: ignore[union-attr]
        loc_matches = list(re.finditer(r"location\s+([^{]+?)\s*\{", srv_body))
        self.assertGreaterEqual(len(loc_matches), 5)

        loc_bodies: dict[str, str] = {}
        srv_only = srv_body
        for lm in reversed(loc_matches):
            body = extract_block(srv_body, lm.end() - 1)
            loc_bodies[lm.group(1).strip()] = body
            end_pos = lm.end() + len(body) + 1
            srv_only = srv_only[: lm.start()] + srv_only[end_pos:]

        def parse_add_headers(block: str) -> list[tuple[str, str]]:
            return re.findall(r'add_header\s+([^\s"]+)\s+"([^"]*)"\s+always;', block)

        def assert_has_exact_sec_headers(label: str, hdrs: list[tuple[str, str]]) -> None:
            for name, expected_val in EXPECTED_SECURITY_HEADERS:
                vals = [v for k, v in hdrs if k == name]
                self.assertEqual(
                    vals,
                    [expected_val],
                    f"[{label}] expected exactly one {name}={expected_val!r}, got {vals!r}",
                )

        assert_has_exact_sec_headers("server", parse_add_headers(srv_only))
        for path in ("/api/", "/api/v1/ws/", "/assets/", "/", "= /healthz"):
            self.assertIn(path, loc_bodies, f"missing location {path}")
            loc_hdrs = parse_add_headers(loc_bodies[path])
            if loc_hdrs:
                # Any location declaring add_header drops server-level inheritance.
                assert_has_exact_sec_headers(f"location {path}", loc_hdrs)

    def test_post_init_validation_and_env_hardening(self) -> None:
        cases = [
            ("data_unmounted", ["--sha", SHA_NEW], {"MOCK_DATA_UNMOUNTED": "1"}, {}, SHA_OLD),
            ("caddy_unmounted", ["--sha", SHA_NEW], {"MOCK_CADDY_UNMOUNTED": "1"}, {}, SHA_OLD),
            ("inode_mismatch", ["--sha", SHA_NEW], {"MOCK_INODE_MISMATCH": "1"}, {}, SHA_OLD),
            ("invalid_sha_arg", ["--sha", "main"], {}, {}, SHA_OLD),
            ("fetch_fail", ["--sha", SHA_NEW], {"MOCK_FETCH_FAIL": "1"}, {}, SHA_OLD),
            ("fetch_mismatch", ["--sha", SHA_NEW], {"MOCK_FETCH_HEAD": SHA_ALT}, {}, SHA_OLD),
            ("non_detached", ["--sha", SHA_NEW], {"MOCK_SYMBOLIC_AFTER_CHECKOUT": "1"}, {}, SHA_OLD),
            ("dirty_after", ["--sha", SHA_NEW], {"MOCK_DIRTY_AFTER_CHECKOUT": "1"}, {}, SHA_OLD),
            ("missing_manifest", ["--sha", SHA_NEW], {}, {"missing_file": "docker-compose.prod.yml"}, SHA_OLD),
            ("corrupt_zero_single_error", [], {}, {"target_sha": "not-a-sha"}, "not-a-sha"),
            ("corrupt_prev_single_error", ["--sha", SHA_NEW], {}, {"target_sha": "line1\nline2"}, "line1\nline2"),
        ]
        items: list[tuple[str, object]] = []
        for label, args, ev, sb_kw, expect_sha in cases:
            def _val(
                a: list[str] = args,
                e: dict[str, str] = ev,
                kw: dict[str, object] = sb_kw,
                es: str = expect_sha,
                lbl: str = label,
            ) -> None:
                sb = Sandbox(self._tmp, self.deploy_compact, **kw)  # type: ignore[arg-type]
                res = sb.run(a, e)
                assert res.returncode != 0, f"{lbl} unexpectedly passed"
                st = status_kv(sb.app_root)
                assert st.get("status") == "failed" and st.get("stage") == "validation", st
                assert int(st.get("exit_code", "0")) != 0
                assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == es
                if "single_error" in lbl:
                    blocks = re.findall(r"^ERROR \[", res.stderr, re.M)
                    assert len(blocks) == 1, f"{lbl}: got {len(blocks)} ERROR blocks: {res.stderr!r}"
                sb.assert_no_secrets(res, lbl)
            items.append((label, _val))

        def _dirty_pre() -> None:
            sb = Sandbox(self._tmp, self.deploy_compact, dirty=True)
            res = sb.run(["--sha", SHA_NEW])
            assert res.returncode != 0 and "Dirty repo" in res.stderr
            assert (sb.app_root / "target_sha").read_text(encoding="utf-8").strip() == SHA_OLD
        items.append(("dirty_pre", _dirty_pre))

        bad_envs = [
            ("env_crlf", VALID_ENV.replace("\n", "\r\n")),
            ("env_placeholder", VALID_ENV.replace(FAKE_JWT, "CHANGE_ME_123456789012345678901234567890")),
            ("env_dup_key", VALID_ENV + "APP_ENV=production\n"),
            ("env_bad_app_env", VALID_ENV.replace("APP_ENV=production", "APP_ENV=staging")),
            ("env_bad_debug", VALID_ENV.replace("DEBUG=false", "DEBUG=true")),
            ("env_bad_bind", VALID_ENV.replace("127.0.0.1", "0.0.0.0")),
            ("env_bad_port", VALID_ENV.replace("8080", "8081")),
            ("env_same_secrets", VALID_ENV.replace(FAKE_JWT, FAKE_PEPPER)),
            ("env_mem_ceiling", VALID_ENV + "DB_MEM_LIMIT=700m\nBACKEND_MEM_LIMIT=700m\nFRONTEND_MEM_LIMIT=128m\n"),
            ("env_cors_glob", VALID_ENV.replace("https://aerofleet.example.com", "https://*.example.com")),
            ("env_cors_trailing_comma", VALID_ENV.replace("https://aerofleet.example.com", "https://aerofleet.example.com,")),
            ("env_cors_http", VALID_ENV.replace("https://aerofleet.example.com", "http://aerofleet.example.com")),
        ]
        for label, env_text in bad_envs:
            def _env(et: str = env_text, lbl: str = label) -> None:
                sb = Sandbox(self._tmp, self.deploy_compact, env_text=et)
                res = sb.run(["--sha", SHA_NEW])
                assert res.returncode != 0, f"{lbl} unexpectedly passed"
                sb.assert_no_secrets(res, lbl)
            items.append((label, _env))

        self._run_parallel(items)


if __name__ == "__main__":
    unittest.main()
