"""Manual smoke test for the Docker sandbox layer.

Not part of pytest. Run directly:
    python scripts/test_sandbox.py

Proves: container start, file write, network-gated pip install,
network-off import check. Should print four lines and exit 0.
"""

from guarded_dep_agent.sandbox import Sandbox


def main() -> int:
    with Sandbox() as sb:
        print("container started")
        sb.write_file("requirements.txt", "h11==0.14.0\n")
        print("file written")
        r = sb.exec(
            ["pip", "install", "-q", "-r", "requirements.txt"],
            network=True,
            timeout=180,
        )
        print(f"install exit={r.exit_code}")
        print(r.stderr[:200] if r.stderr else "(no stderr)")
        r2 = sb.exec(
            ["python", "-c", "import h11; print(h11.__version__)"],
            network=False,
        )
        print(f"verify exit={r2.exit_code} stdout={r2.stdout.strip()}")
        return 0 if (r.exit_code == 0 and r2.exit_code == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
