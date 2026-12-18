"""One directory has one key on macOS, however its accented letters are spelled."""
import os
import subprocess
import sys
import unicodedata

import pytest

from tokeneconomizer.plugin import paths
from tokeneconomizer.plugin.paths import repo_identity

NAME = "za\u017c\u00f3\u0142\u0107"
NFC, NFD = (unicodedata.normalize(form, NAME) for form in ("NFC", "NFD"))


def test_both_spellings_of_a_directory_are_one_repository(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "_MACOS", True)
    composed, decomposed = (repo_identity(str(tmp_path / n / "sub"), {}) for n in (NFC, NFD))
    assert composed == decomposed
    assert NFC in composed.root


def test_elsewhere_the_two_spellings_stay_two_directories(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "_MACOS", False)
    assert repo_identity(str(tmp_path / NFC), {}).key != repo_identity(str(tmp_path / NFD), {}).key


@pytest.mark.skipif(sys.platform != "darwin", reason="needs a macOS file system")
def test_a_checkout_without_a_remote_has_one_key_too(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path / NFC)], check=True)
    os.makedirs(tmp_path / NFC / "sub")
    ids = [repo_identity(str(tmp_path / n / "sub"), {}) for n in (NFC, NFD)]
    assert ids[0] == ids[1]
    assert ids[0].how == paths.BY_PATH
