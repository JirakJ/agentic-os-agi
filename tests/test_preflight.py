"""Preflight pipeline test against a throwaway python repo (attestation red -> green)."""
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PY = sys.executable


def make_repo(tmp_path: pathlib.Path, code: str) -> pathlib.Path:
    repo = tmp_path / "proj"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    (repo / "app.py").write_text(code)
    (repo / "preflight.toml").write_text(
        'schema_version = 1\nproject_type = "library"\nlanguages = ["python"]\n'
        '[commands]\nlint = "python3 -m compileall -q ."\n'
        'test = "python3 -c \'import app\'"\n')
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    return repo


def run_preflight(repo: pathlib.Path) -> tuple[int, dict]:
    r = subprocess.run([PY, str(ROOT / "scripts" / "preflight.py")], cwd=repo,
                       capture_output=True, text=True, timeout=180)
    tree = subprocess.run(["git", "write-tree"], cwd=repo, capture_output=True,
                          text=True, check=True).stdout.strip()
    att_file = repo / ".git" / "jj-attest" / f"{tree}.json"
    att = json.loads(att_file.read_text()) if att_file.exists() else {}
    return r.returncode, att


def test_red_on_syntax_error(tmp_path):
    repo = make_repo(tmp_path, "def broken(:\n")
    rc, att = run_preflight(repo)
    assert rc == 1 and att.get("overall") == "red"
    assert att["results"]["lint"]["status"] == "fail"


def test_green_on_valid_code_and_tree_keyed(tmp_path):
    repo = make_repo(tmp_path, "x = 41 + 1\n")
    rc, att = run_preflight(repo)
    assert rc == 0, att
    assert att.get("overall") == "green"
    tree = subprocess.run(["git", "write-tree"], cwd=repo, capture_output=True,
                          text=True, check=True).stdout.strip()
    assert att["tree_hash"] == tree and att["ttl_s"] == 1800


def deps_step(tmp_path, monkeypatch, severity: str | None, rc: int):
    """step_deps against a stand-in scanner that prints a report as long and as noisy as the real one."""
    vulns = [{"id": "GHSA-test", "details": "x" * 5000, "database_specific": {"severity": severity}}]
    report = {"results": [{"packages": [{"package": {"name": "pillow"}, "vulnerabilities": vulns}]}]}
    tool = tmp_path / "bin" / "osv-scanner"
    tool.parent.mkdir()
    (tmp_path / "report.json").write_text(json.dumps(report) if severity else "")
    tool.write_text(f"#!/bin/sh\ncat '{tmp_path}/report.json'\necho 'Scanned {{9 packages}}' >&2\nexit {rc}\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tool.parent}:/usr/bin:/bin")
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import preflight
    return preflight.step_deps(tmp_path, {"security": {"strict": True, "fail_on_cvss": 7.0},
                                          "budgets": {"deps_s": 20}})


def test_deps_below_the_threshold_pass_even_in_a_long_report(tmp_path, monkeypatch):
    status, summary = deps_step(tmp_path, monkeypatch, "MODERATE", 1)
    assert status == "pass", summary


def test_deps_high_severity_fails_and_names_the_package(tmp_path, monkeypatch):
    status, summary = deps_step(tmp_path, monkeypatch, "HIGH", 1)
    assert status == "fail" and "pillow: GHSA-test (HIGH)" in summary


def test_deps_scanner_error_without_a_report_fails(tmp_path, monkeypatch):
    status, summary = deps_step(tmp_path, monkeypatch, None, 2)
    assert status == "fail" and "Scanned" in summary
