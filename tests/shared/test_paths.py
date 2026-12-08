"""Tests for the project's folders: that the shipped config is valid and the folders sit in the repo."""

from __future__ import annotations

from app.lib.shared.paths import outputs_dir, processed_dir, raw_dir
from app.lib.shared.settings import REPO_ROOT


class TestFolders:
    def test_every_folder_is_inside_the_repo(self) -> None:
        for folder in (raw_dir(), processed_dir(), outputs_dir()):
            assert folder.is_relative_to(REPO_ROOT)

    def test_the_three_folders_differ(self) -> None:
        assert len({raw_dir(), processed_dir(), outputs_dir()}) == 3

    def test_processed_is_not_inside_raw(self) -> None:
        assert not processed_dir().is_relative_to(raw_dir())
