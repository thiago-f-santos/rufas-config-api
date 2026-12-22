import hashlib
import json
import os
from importlib import resources
from pathlib import Path

import pytest

from rufas_config_api.scenarios.template import TEMPLATE_PACKAGE

RUFAS_REPO = Path(os.environ.get("RUFAS_REPO", "/home/eduardo/projects/RuFaS"))


def _source() -> dict:
    return json.loads(resources.files(TEMPLATE_PACKAGE).joinpath("source.json").read_text())


def _local_bytes(name: str) -> bytes:
    return resources.files(TEMPLATE_PACKAGE).joinpath(name).read_bytes()


@pytest.mark.parametrize("key", sorted(_source()["files"]))
def test_template_file_matches_pinned_sha256(key):
    entry = _source()["files"][key]
    assert hashlib.sha256(_local_bytes(entry["local"])).hexdigest() == entry["sha256"]


@pytest.mark.skipif(not RUFAS_REPO.is_dir(), reason="set RUFAS_REPO to the RuFaS fork checkout")
@pytest.mark.parametrize("key", sorted(_source()["files"]))
def test_template_file_matches_rufas_fork(key):
    entry = _source()["files"][key]
    assert (RUFAS_REPO / entry["rufas_path"]).read_bytes() == _local_bytes(entry["local"])
