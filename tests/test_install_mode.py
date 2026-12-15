"""Exercise the first installer prompt and pre-backup gates in a scratch checkout."""

from pathlib import Path
import subprocess

import pytest

DEPLOY = Path(__file__).resolve().parents[1] / "deployment"


def terminal(command, reply):
    """Run a Bash menu on a real pseudo-terminal."""
    return subprocess.run(["script", "-qec", command, "/dev/null"], input=reply,
                          capture_output=True, text=True, timeout=15)


@pytest.fixture
def checkout(tmp_path):
    """Simulate only local files, never system services."""
    root = tmp_path / "checkout"
    for folder in ("deployment", ".venv/bin", "data", "units"):
        (root / folder).mkdir(parents=True)
    (root / "app.py").write_text('APP_VERSION = "v20250201a"\n')
    (root / "deployment/update.sh").write_text('echo "dispatch $1"\n')
    (root / "deployment/maintenance-wizard.sh").write_text('echo "dispatch $1"\n')
    return root


def installed(root):
    """Provide the files required for an existing installation."""
    (root / "data/stratscorer.db").write_text("preserve")
    (root / ".venv/bin/python").touch(mode=0o755)
    for service in ("web", "worker", "redis"):
        (root / f"units/stratscorer-{service}.service").touch()


def menu(root):
    """Print a sentinel only if a fresh installation would proceed."""
    return (f'bash -ec \'source "{DEPLOY}/install-mode.sh"; INSTALL_DIR="{root}"; '
            'select_installation "$INSTALL_DIR" "$INSTALL_DIR/units"; echo FRESH\'')


@pytest.mark.parametrize("reply,action", [("\n", "cancelled"), ("0\n", "cancelled"),
                                          ("1\n", "dispatch 1"), ("4\n", "dispatch 4"), ("2\n", "dispatch --reinstall"),
                                          ("3\n", "dispatch --guided")])
def test_existing_menu(checkout, reply, action):
    """An installed host cannot take the fresh path, even by explicit selection."""
    installed(checkout)
    result = terminal(menu(checkout), reply)
    assert result.returncode == 0 and action in result.stdout
    assert "FRESH" not in result.stdout
    assert (checkout / "data/stratscorer.db").read_text() == "preserve"


def test_fresh_prompt(checkout):
    """A fresh interactive installation needs explicit consent."""
    assert "FRESH" in terminal(menu(checkout), "1\n").stdout
    assert "cancelled" in terminal(menu(checkout), "\n").stdout


@pytest.mark.parametrize("marker", ["data/stratscorer.db", "data/stratscorer.db-wal",
                                    "units/stratscorer-web.service", "db/stratscorer.db"])
def test_partial_install(checkout, marker):
    """An ambiguous state never creates a new database."""
    (checkout / "db").mkdir()
    (checkout / marker).touch()
    result = terminal(menu(checkout), "1\n")
    assert result.returncode and "Incomplete" in result.stdout


def test_unattended(checkout):
    """Only a genuinely new unattended install may continue."""
    def run():
        return subprocess.run(["bash", "-c", menu(checkout)], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True)
    assert "FRESH" in run().stdout
    installed(checkout)
    assert run().returncode != 0


@pytest.mark.parametrize("version", ["v20250229a", "20250101", "v20251231aa", "unknown"])
def test_invalid_release(checkout, version):
    """Refuse invalid dates and formats."""
    (checkout / "app.py").write_text(f'APP_VERSION = "{version}"\n')
    assert terminal(menu(checkout), "1\n").returncode != 0


@pytest.mark.parametrize("target,answer,expected", [
    ("v20250201a", "", "Already at this release"),
    ("v20250131z", "", "Downgrade refused"),
    ("v20250201b", "n", "Cancelled"),
    ("v20250202a", "UPGRADE", "Refusing to update without a verified recovery point"),
])
def test_upgrade_check(checkout, target, answer, expected):
    """Use real local Git commits and abort before any service operation."""
    installed(checkout)
    source = checkout / "deployment"
    (source / "install-mode.sh").write_bytes((DEPLOY / "install-mode.sh").read_bytes())
    (source / "backup.sh").write_text("exit 1\n")
    script = (DEPLOY / "update.sh").read_text()
    script = script.replace("/opt/ss26", str(checkout)).replace("/etc/systemd/system", str(checkout / "units"))
    script = script.replace('if [[ $EUID -ne 0 ]]; then', 'if false; then')
    script = script.replace('runuser -u "$git_user" -- git', 'git')
    script = script.replace('cd "$INSTALL_DIR" || exit 1',
                            'systemctl() { [[ "$1" == is-active ]] && return 3; exit 99; }\n'
                            'cd "$INSTALL_DIR" || exit 1')
    (source / "update.sh").write_text(script)

    def git(*args):
        return subprocess.check_output(["git", "-C", str(checkout), *args], text=True).strip()

    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    git("add", "-f", ".")
    git("commit", "-qm", "base")
    old = git("rev-parse", "HEAD")
    git("switch", "-qc", "target")
    (checkout / "app.py").write_text(f'APP_VERSION = "{target}"\n')
    git("commit", "--allow-empty", "-qam", "candidate")
    git("switch", "-q", "main")
    remote = checkout.parent / "remote"
    git("clone", "-q", "--bare", ".", str(remote))
    git("-C", str(remote), "branch", "-f", "main", "target")
    git("remote", "add", "origin", str(remote))
    result = terminal(f'bash "{source}/update.sh" --guided', answer + "\n")
    assert expected in result.stdout
    assert "Stopping services" not in result.stdout and git("rev-parse", "HEAD") == old
