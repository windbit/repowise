"""Which database a table name in several repos belongs to."""

from __future__ import annotations

from pathlib import Path

from repowise.core.workspace.extractors.data import DataExtractor
from repowise.core.workspace.matching import run_matching
from repowise.core.workspace.matching.common import AMBIGUOUS_PROVIDER


def _write(repo: Path, rel: str, content: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _extract(root: Path, *aliases: str) -> list:
    return [c for alias in aliases for c in DataExtractor().extract(root / alias, alias)]


def _two_databases(root: Path) -> None:
    """``console`` and ``bot`` both create ``users``; only console has payments."""
    _write(
        root / "console",
        "db/001.sql",
        "CREATE TABLE users (id INT);\nCREATE TABLE payments (id INT);",
    )
    _write(
        root / "console",
        "src/accounts.py",
        'q = "SELECT id FROM users WHERE id = 1"\n',
    )
    _write(root / "bot", "db/001.sql", "CREATE TABLE users (id INT);\nCREATE TABLE chats (id INT);")


def _pairs(links: list) -> list[tuple[str, str]]:
    return sorted((k.consumer_repo, k.provider_repo) for k in links)


class TestOwnDatabase:
    def test_a_reader_whose_service_defines_the_table_links_to_no_other_repo(
        self, tmp_path: Path
    ) -> None:
        _two_databases(tmp_path)
        state = run_matching(_extract(tmp_path, "console", "bot"))
        assert state.links == []

    def test_a_reader_of_a_modelled_table_still_reaches_the_owner(self, tmp_path: Path) -> None:
        _write(tmp_path / "api", "db/schema.sql", "CREATE TABLE refunds (id INT);")
        _write(
            tmp_path / "admin",
            "app/models.py",
            'class Refund(Base):\n    __tablename__ = "refunds"\n',
        )
        _write(tmp_path / "admin", "app/job.py", 'q = "SELECT id FROM refunds WHERE x = 1"\n')
        state = run_matching(_extract(tmp_path, "api", "admin"))
        assert ("admin", "api") in _pairs(state.links)


class TestSeveralDatabases:
    def test_sibling_tables_name_the_database(self, tmp_path: Path) -> None:
        _two_databases(tmp_path)
        _write(
            tmp_path / "ops",
            "scripts/funnel.py",
            'q = "SELECT u.id FROM users u JOIN payments p ON p.user_id = u.id WHERE u.id = 1"\n',
        )
        state = run_matching(_extract(tmp_path, "console", "bot", "ops"))
        assert _pairs(state.links) == [("ops", "console"), ("ops", "console")]

    def test_a_lone_ambiguous_table_links_to_none(self, tmp_path: Path) -> None:
        _two_databases(tmp_path)
        _write(tmp_path / "ops", "job.py", 'q = "SELECT id FROM users WHERE id = 1"\n')
        contracts = _extract(tmp_path, "console", "bot", "ops")
        state = run_matching(contracts)
        assert state.links == []
        (reader,) = [c for c in contracts if c.repo == "ops"]
        assert reader.meta[AMBIGUOUS_PROVIDER] is True

    def test_siblings_every_database_declares_name_none(self, tmp_path: Path) -> None:
        _two_databases(tmp_path)
        _write(
            tmp_path / "ops",
            "job.py",
            'q = "SELECT u.id FROM users u JOIN users v ON v.id = u.id"\n'
            'r = "SELECT id FROM users"\n',
        )
        assert run_matching(_extract(tmp_path, "console", "bot", "ops")).links == []


class TestEmbeddedReaders:
    def _helper_repo(self, root: Path) -> None:
        _write(root / "agent", "store.py", "import sqlite3\n")
        _write(root / "agent", "state_a.py", 'q = "SELECT id FROM messages WHERE x = 1"\n')
        _write(
            root / "agent",
            "state_b.py",
            'import sqlite3\nq = "SELECT id FROM messages WHERE y = 1"\n',
        )
        _write(root / "agent", "api.py", "URL = 'postgresql://db/app'\n")
        _write(root / "bot", "db/001.sql", "CREATE TABLE messages (id INT);")

    def test_a_helper_reading_an_embedded_table_is_embedded_too(self, tmp_path: Path) -> None:
        self._helper_repo(tmp_path)
        contracts = _extract(tmp_path, "agent", "bot")
        readers = [c for c in contracts if c.repo == "agent"]
        assert {c.meta.get("embedded") for c in readers} == {"sqlite"}
        assert run_matching(contracts).links == []

    def test_a_table_declared_on_a_server_keeps_the_file_tag(self, tmp_path: Path) -> None:
        self._helper_repo(tmp_path)
        _write(tmp_path / "agent", "db/001.sql", "CREATE TABLE messages (id INT);")
        readers = [
            c
            for c in _extract(tmp_path, "agent")
            if c.role == "consumer" and c.file_path == "state_a.py"
        ]
        assert "embedded" not in readers[0].meta
