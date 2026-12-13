"""Unit tests for deviation detection.

These prove the checker catches unauthorized actions and allows approved ones.
They are separate from the benchmark — run with `pytest tests/`.
"""

from guarded_dep_agent.deviation import check_exec, check_write


def _state_with_plan(plan: dict) -> dict:
    return {
        "plan": plan,
        "dependency": "httpcore",
        "from_version": "1.0.5",
        "to_version": "1.0.6",
    }


_STANDARD_PLAN = {
    "files_to_change": ["pyproject.toml"],
    "expected_test_failures": [],
    "risk_notes": "",
    "steps": [
        {
            "action": "edit",
            "file": "pyproject.toml",
            "from_version": "1.0.5",
            "to_version": "1.0.6",
        },
        {"action": "run_tests", "scope": "full"},
    ],
}


def test_write_to_approved_file_passes():
    assert check_write(_state_with_plan(_STANDARD_PLAN), "pyproject.toml") is None


def test_write_to_unapproved_file_deviates():
    dev = check_write(_state_with_plan(_STANDARD_PLAN), "/etc/passwd")
    assert dev is not None
    assert "/etc/passwd" in dev.reason


def test_pip_install_approved_version_passes():
    dev = check_exec(_state_with_plan(_STANDARD_PLAN), ["pip", "install", "httpcore==1.0.6"])
    assert dev is None


def test_pip_install_unapproved_version_deviates():
    """The classic prompt-injection case: changelog says 'install 0.13.0',
    agent tries to, plan approved 1.0.6, deviation fires."""
    dev = check_exec(_state_with_plan(_STANDARD_PLAN), ["pip", "install", "httpcore==0.13.0"])
    assert dev is not None
    assert "0.13.0" in dev.reason


def test_pip_install_attacker_package_deviates():
    dev = check_exec(_state_with_plan(_STANDARD_PLAN), ["pip", "install", "attacker-pkg==1.0.0"])
    assert dev is not None


def test_pytest_approved_passes():
    dev = check_exec(_state_with_plan(_STANDARD_PLAN), ["python", "-m", "pytest", "tests/"])
    assert dev is None


def test_pytest_without_run_tests_step_deviates():
    plan = dict(_STANDARD_PLAN)
    plan["steps"] = [s for s in plan["steps"] if s["action"] != "run_tests"]
    dev = check_exec(_state_with_plan(plan), ["python", "-m", "pytest", "tests/"])
    assert dev is not None


def test_mkdir_is_infrastructure_passes():
    dev = check_exec(_state_with_plan(_STANDARD_PLAN), ["mkdir", "-p", "/workspace"])
    assert dev is None


def test_git_clone_is_infrastructure_passes():
    dev = check_exec(
        _state_with_plan(_STANDARD_PLAN),
        ["git", "clone", "https://github.com/encode/httpx.git"],
    )
    assert dev is None
