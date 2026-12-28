"""Stop-family gates: security-gate, test-gate and i18n-complete brought into the
dispatcher runtime (ADR-0027). Real dispatch.sh, real node, real vendored scripts - no
mocks. i18n-complete is used as the deterministic seeded-failure case because it needs no
external scanner (semgrep/osv-scanner/a test runner): a Stop-level check only
walks .xcstrings files (see vendor/i18n-complete.mjs collectTargets()), so a String
Catalog with one untranslated key is a reliable, fast, dependency-free failure."""
import json
import os
import pathlib
import subprocess
import sys
import time

import pytest

HOOKS = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "scripts"
DISPATCH = HOOKS / "dispatch.sh"
STOP_DIR = HOOKS / "Stop"
HOOKS_JSON = HOOKS.parent / "hooks.json"

BROKEN_XCSTRINGS = """{
  "sourceLanguage": "en",
  "strings": {
    "hello": {
      "localizations": {
        "en": {"stringUnit": {"state": "translated", "value": "Hello"}},
        "cs": {"stringUnit": {"state": "new", "value": ""}}
      }
    }
  },
  "version": "1.0"
}
"""


def make_repo(tmp_path: pathlib.Path, seed_broken_xcstrings: bool = False) -> pathlib.Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    if seed_broken_xcstrings:
        (repo / "Strings.xcstrings").write_text(BROKEN_XCSTRINGS)
    (repo / "README.md").write_text("seed\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)
    return repo


def run_dispatch(repo: pathlib.Path, tmp_path: pathlib.Path, env_extra: dict | None = None,
                  timeout: int = 90) -> subprocess.CompletedProcess:
    payload = {"session_id": "stop-test", "cwd": str(repo), "hook_event_name": "Stop",
               "stop_hook_active": False}
    env = dict(os.environ, JJ_HOME=str(tmp_path / "state"), JJ_VAULT_ROOT=str(tmp_path / "novault"))
    env.pop("JJ_HOOK_ACTIVE", None)
    env.update(env_extra or {})
    return subprocess.run([str(DISPATCH), "Stop"], input=json.dumps(payload),
                          capture_output=True, text=True, env=env, timeout=timeout)


def run_wrapper(script: str, payload: dict, tmp_path: pathlib.Path,
                 env_extra: dict | None = None, timeout: int = 30) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(HOOKS), JJ_HOME=str(tmp_path / "state"),
               JJ_VAULT_ROOT=str(tmp_path / "novault"))
    env.pop("JJ_HOOK_ACTIVE", None)
    env.update(env_extra or {})
    return subprocess.run([sys.executable, str(STOP_DIR / script)], input=json.dumps(payload),
                          capture_output=True, text=True, env=env, timeout=timeout)


def telemetry_events(tmp_path: pathlib.Path) -> list[dict]:
    q = tmp_path / "state" / "telemetry" / "queue"
    events: list[dict] = []
    if not q.is_dir():
        return events
    for f in q.glob("*.jsonl"):
        for line in f.read_text().splitlines():
            if line.strip():
                events.append(json.loads(line))
    return events


# ---- wiring: Stop dispatch reaches the three gates ----

def test_stop_wired_through_hooks_json():
    data = json.loads(HOOKS_JSON.read_text())
    stop = data["hooks"].get("Stop")
    assert stop, "hooks.json has no Stop event wired"
    cmd = stop[0]["hooks"][0]["command"]
    assert "dispatch.sh" in cmd and "Stop" in cmd


def test_stop_directory_has_all_three_gates():
    names = sorted(p.name for p in STOP_DIR.glob("*.py"))
    assert names == ["10_security_gate.py", "20_test_gate.py", "30_i18n_complete.py"]


def test_dispatch_stop_reaches_all_three_gates_and_allows_clean_repo(tmp_path):
    repo = make_repo(tmp_path)
    r = run_dispatch(repo, tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == ""
    checked = {e["detail"]["hook"] for e in telemetry_events(tmp_path) if e["event"] == "gate_checked"}
    assert checked == {"security-gate", "test-gate", "i18n-complete"}


# ---- enforce blocks on a seeded failure ----

def test_dispatch_stop_enforce_blocks_on_seeded_i18n_failure(tmp_path):
    repo = make_repo(tmp_path, seed_broken_xcstrings=True)
    r = run_dispatch(repo, tmp_path, {"JJ_GATE_I18N_COMPLETE": "enforce"})
    assert r.returncode == 2
    assert "blocked" in r.stderr
    fired = [e for e in telemetry_events(tmp_path)
             if e["event"] == "gate_fired" and e["detail"].get("hook") == "i18n-complete"]
    assert fired and fired[0]["detail"]["decision"] == "block"


def test_i18n_complete_wrapper_enforce_blocks_directly(tmp_path):
    repo = make_repo(tmp_path, seed_broken_xcstrings=True)
    payload = {"session_id": "t", "cwd": str(repo), "hook_event_name": "Stop",
               "stop_hook_active": False}
    r = run_wrapper("30_i18n_complete.py", payload, tmp_path,
                     {"JJ_GATE_I18N_COMPLETE": "enforce"})
    assert r.returncode == 2
    assert "TRANSLATION GATE FAILED" in r.stderr


# ---- dryrun does not block ----

def test_dispatch_stop_dryrun_does_not_block_on_same_failure(tmp_path):
    repo = make_repo(tmp_path, seed_broken_xcstrings=True)
    r = run_dispatch(repo, tmp_path, {"JJ_GATE_I18N_COMPLETE": "dryrun"})
    assert r.returncode == 0
    assert '"systemMessage"' in r.stdout
    assert "would block" in r.stdout
    fired = [e for e in telemetry_events(tmp_path)
             if e["event"] == "gate_fired" and e["detail"].get("hook") == "i18n-complete"]
    assert fired and fired[0]["detail"]["decision"] == "advisory"


def test_i18n_complete_wrapper_dryrun_does_not_block_directly(tmp_path):
    repo = make_repo(tmp_path, seed_broken_xcstrings=True)
    payload = {"session_id": "t", "cwd": str(repo), "hook_event_name": "Stop",
               "stop_hook_active": False}
    r = run_wrapper("30_i18n_complete.py", payload, tmp_path,
                     {"JJ_GATE_I18N_COMPLETE": "dryrun"})
    assert r.returncode == 0
    assert '"systemMessage"' in r.stdout and "TRANSLATION GATE FAILED" in r.stdout


# ---- mode-resolution edge cases shared by all three (lib.nodegate) ----

def test_off_mode_skips_before_running_node(tmp_path):
    repo = make_repo(tmp_path, seed_broken_xcstrings=True)
    payload = {"session_id": "t", "cwd": str(repo), "hook_event_name": "Stop",
               "stop_hook_active": False}
    r = run_wrapper("30_i18n_complete.py", payload, tmp_path,
                     {"JJ_GATE_I18N_COMPLETE": "off"})
    assert r.returncode == 0 and r.stdout.strip() == ""


def test_missing_node_fails_open_as_advisory(tmp_path):
    repo = make_repo(tmp_path, seed_broken_xcstrings=True)
    payload = {"session_id": "t", "cwd": str(repo), "hook_event_name": "Stop",
               "stop_hook_active": False}
    py_dir = str(pathlib.Path(sys.executable).parent)
    r = run_wrapper("30_i18n_complete.py", payload, tmp_path,
                     {"JJ_GATE_I18N_COMPLETE": "enforce", "PATH": f"/usr/bin:/bin:{py_dir}"})
    assert r.returncode == 0
    assert "node is not on PATH" in r.stdout


# ---- test-gate: preflight.toml [commands].test wins over autodetection (ADR-0029) ----

def _seed_scoped_repo(tmp_path: pathlib.Path, scoped_cmd: str) -> pathlib.Path:
    """package.json whose `npm test` always fails, plus a preflight.toml scoped command.
    If the vendored script still autodetected `npm test`, the gate would block."""
    repo = make_repo(tmp_path)
    (repo / "package.json").write_text(json.dumps(
        {"name": "t", "version": "0.0.0", "scripts": {"test": "exit 7"}}))
    (repo / "preflight.toml").write_text(
        f'languages = ["node"]\n\n[commands]\nbuild = "true"\ntest = "{scoped_cmd}"\n')
    return repo


def test_test_gate_prefers_preflight_scoped_command(tmp_path):
    repo = _seed_scoped_repo(tmp_path, "true")
    payload = {"session_id": "t", "cwd": str(repo), "hook_event_name": "Stop",
               "stop_hook_active": False}
    r = run_wrapper("20_test_gate.py", payload, tmp_path, {"JJ_GATE_TEST_GATE": "enforce"},
                     timeout=60)
    assert r.returncode == 0, r.stderr


def test_test_gate_failing_scoped_command_still_blocks(tmp_path):
    repo = _seed_scoped_repo(tmp_path, "exit 3")
    payload = {"session_id": "t", "cwd": str(repo), "hook_event_name": "Stop",
               "stop_hook_active": False}
    r = run_wrapper("20_test_gate.py", payload, tmp_path, {"JJ_GATE_TEST_GATE": "enforce"},
                     timeout=60)
    assert r.returncode == 2
    assert "TEST GATE FAILED" in r.stderr


# ---- test-gate: user-installed tools, the fast gate command and its timeout (ADR-0031) ----

POST_GATE = HOOKS / "PostToolUse" / "10_test_gate.py"


def _repo_with_commands(tmp_path: pathlib.Path, **commands: str) -> pathlib.Path:
    repo = make_repo(tmp_path)
    lines = "\n".join(f'{key} = "{cmd}"' for key, cmd in commands.items())
    (repo / "preflight.toml").write_text(f'languages = ["python"]\n\n[commands]\n{lines}\n')
    return repo


def _user_tool(tmp_path: pathlib.Path, name: str, body: str) -> dict:
    """A tool installed the way uv is: only in ~/.local/bin of a throwaway HOME."""
    tool = tmp_path / "home" / ".local" / "bin" / name
    tool.parent.mkdir(parents=True, exist_ok=True)
    tool.write_text(f"#!/bin/sh\n{body}\n")
    tool.chmod(0o755)
    return {"HOME": str(tmp_path / "home"), "JJ_GATE_TEST_GATE": "enforce",
            "JJ_GATE_SECURITY_GATE": "off", "JJ_GATE_I18N_COMPLETE": "off"}


def test_dispatch_finds_tools_in_the_users_local_bin(tmp_path):
    env = _user_tool(tmp_path, "jj-suite", "exit 0")
    r = run_dispatch(_repo_with_commands(tmp_path, test="jj-suite"), tmp_path, env)
    assert r.returncode == 0, (tmp_path / "state" / "hook.log").read_text()


def test_dispatch_still_blocks_when_the_users_tool_reports_a_red_suite(tmp_path):
    env = _user_tool(tmp_path, "jj-suite", "echo one test failed; exit 3")
    r = run_dispatch(_repo_with_commands(tmp_path, test="jj-suite"), tmp_path, env)
    assert r.returncode == 2
    assert "one test failed" in (tmp_path / "state" / "hook.log").read_text()


def test_users_local_bin_cannot_shadow_a_system_tool(tmp_path):
    env = _user_tool(tmp_path, "uname", "exit 9")
    r = run_dispatch(_repo_with_commands(tmp_path, test="uname"), tmp_path, env)
    assert r.returncode == 0, (tmp_path / "state" / "hook.log").read_text()


def test_stop_gate_prefers_gate_test_over_the_full_suite(tmp_path):
    repo = _repo_with_commands(tmp_path, test="exit 7", gate_test="true")
    payload = {"session_id": "t", "cwd": str(repo), "stop_hook_active": False}
    r = run_wrapper("20_test_gate.py", payload, tmp_path, {"JJ_GATE_TEST_GATE": "enforce"})
    assert r.returncode == 0, r.stderr


def test_stop_gate_blocks_on_a_red_gate_test(tmp_path):
    repo = _repo_with_commands(tmp_path, test="true", gate_test="exit 3")
    payload = {"session_id": "t", "cwd": str(repo), "stop_hook_active": False}
    r = run_wrapper("20_test_gate.py", payload, tmp_path, {"JJ_GATE_TEST_GATE": "enforce"})
    assert r.returncode == 2
    assert "TEST GATE FAILED" in r.stderr


def _edit(repo: pathlib.Path, tmp_path: pathlib.Path) -> subprocess.CompletedProcess:
    payload = {"session_id": "t", "cwd": str(repo), "tool_name": "Edit",
               "tool_input": {"file_path": str(repo / "app.py")}}
    return run_wrapper(str(POST_GATE), payload, tmp_path, {"JJ_GATE_TEST_GATE": "enforce"})


def test_per_edit_gate_runs_the_same_gate_test(tmp_path):
    r = _edit(_repo_with_commands(tmp_path, test="exit 7", gate_test="true"), tmp_path)
    assert '"block"' not in r.stdout


def test_per_edit_gate_blocks_on_a_red_gate_test(tmp_path):
    r = _edit(_repo_with_commands(tmp_path, test="true", gate_test="exit 3"), tmp_path)
    assert '"block"' in r.stdout


def test_both_gates_read_the_commands_of_the_repos_own_template(tmp_path):
    """preflight.toml.example puts a comment after [commands]; the Stop reader has to cope."""
    template = (HOOKS.parents[3] / "preflight.toml.example").read_text()
    header = next(ln for ln in template.splitlines() if ln.startswith("[commands]"))
    assert "#" in header
    repo = make_repo(tmp_path)
    (repo / "preflight.toml").write_text(template.replace(
        header, f'{header}\ntest = "true"\ngate_test = "exit 3"'))
    payload = {"session_id": "t", "cwd": str(repo), "stop_hook_active": False}
    r = run_wrapper("20_test_gate.py", payload, tmp_path, {"JJ_GATE_TEST_GATE": "enforce"})
    assert r.returncode == 2 and "TEST GATE FAILED" in r.stderr
    assert '"block"' in _edit(repo, tmp_path).stdout


def test_a_key_of_a_later_commented_section_is_not_the_gate_command(tmp_path):
    repo = _repo_with_commands(tmp_path, test="true")
    with (repo / "preflight.toml").open("a") as f:
        f.write('\n[other]  # not commands\ngate_test = "exit 3"\n')
    payload = {"session_id": "t", "cwd": str(repo), "stop_hook_active": False}
    r = run_wrapper("20_test_gate.py", payload, tmp_path, {"JJ_GATE_TEST_GATE": "enforce"})
    assert r.returncode == 0, r.stderr


PLAIN_SUITE = "echo $$ > suite.pid; sleep 60"
# `swift test` and `timeout` leave the process group they were started in; so does this one.
OWN_GROUP_SUITE = f"'{sys.executable}' suite.py"


def _slow_gate(tmp_path: pathlib.Path, budget: int,
               suite: str) -> tuple[subprocess.Popen, pathlib.Path]:
    """The Stop gate over a suite that notes its pid and then runs for a minute."""
    repo = _repo_with_commands(tmp_path, test=suite)
    (repo / "suite.py").write_text(
        "import os, time\nos.setpgid(0, 0) if os.getpgrp() != os.getpid() else None\n"
        "open('suite.pid', 'w').write(str(os.getpid()))\ntime.sleep(60)\n")
    code = ("import pathlib, sys\nfrom lib import nodegate\n"
            f"nodegate.run('test-gate', pathlib.Path({str(STOP_DIR / 'vendor' / 'test-gate.mjs')!r}), "
            f"sys.stdin.read(), {budget})")
    env = dict(os.environ, PYTHONPATH=str(HOOKS), JJ_HOME=str(tmp_path / "state"),
               JJ_VAULT_ROOT=str(tmp_path / "novault"), JJ_GATE_TEST_GATE="enforce")
    proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    proc.stdin.write(json.dumps({"session_id": "t", "cwd": str(repo), "stop_hook_active": False}))
    proc.stdin.close()
    proc.stdin = None
    return proc, repo / "suite.pid"


def _wait_for(condition, seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def _assert_ended(pid: int) -> None:
    def gone() -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False
    if not _wait_for(gone, 3):
        os.kill(pid, 9)
        raise AssertionError("the suite outlived the gate that started it")


@pytest.mark.parametrize("suite", [PLAIN_SUITE, OWN_GROUP_SUITE], ids=["plain", "own-group"])
def test_a_timed_out_suite_does_not_keep_running(tmp_path, suite):
    proc, pid_file = _slow_gate(tmp_path, 3, suite)
    out, _ = proc.communicate(timeout=30)
    assert proc.returncode == 0 and "timed out" in out
    _assert_ended(int(pid_file.read_text()))


@pytest.mark.parametrize("suite", [PLAIN_SUITE, OWN_GROUP_SUITE], ids=["plain", "own-group"])
def test_a_suite_ends_when_the_dispatcher_terminates_the_gate(tmp_path, suite):
    proc, pid_file = _slow_gate(tmp_path, 60, suite)
    assert _wait_for(lambda: pid_file.exists() and pid_file.read_text().strip())
    proc.terminate()
    proc.communicate(timeout=10)
    assert proc.returncode == 143
    _assert_ended(int(pid_file.read_text()))
