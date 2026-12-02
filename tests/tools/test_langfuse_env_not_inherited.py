"""A metadata-capture profile spawned from a full-capture parent must record metadata."""
import os

from hermes_cli.env_loader import load_hermes_dotenv
from tools.environments.local import strip_launch_profile_env


def test_metadata_profile_spawned_from_full_parent_records_metadata(tmp_path, monkeypatch):
    root = tmp_path / "hermes"
    larry = root / "profiles" / "larry"
    larry.mkdir(parents=True)
    (root / ".env").write_text("HERMES_MODEL=m\n")  # parent's full capture is exported, not in .env
    (larry / ".env").write_text("HERMES_LANGFUSE_CAPTURE=metadata\n")
    monkeypatch.setenv("HERMES_HOME", str(root))
    parent_env = {"HERMES_LANGFUSE_CAPTURE": "full", "HERMES_LANGFUSE_ENV": "doug", "PATH": "/bin"}

    child_env = strip_launch_profile_env(dict(parent_env), larry)
    assert not any(k.startswith("HERMES_LANGFUSE_") for k in child_env)
    assert child_env["PATH"] == "/bin"

    # The child process then loads its own profile .env, which is the only source left.
    monkeypatch.setattr(os, "environ", child_env)
    load_hermes_dotenv(hermes_home=larry)
    assert os.environ["HERMES_LANGFUSE_CAPTURE"] == "metadata"
