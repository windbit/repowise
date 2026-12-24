"""App-to-database contract extraction.

Scans source files for table *providers* (DDL, migrations, ORM entities) and
table *consumers* (SQL string literals and query builders in app code). Each recogniser is an
independent dialect module registered in :data:`PROVIDER_DIALECTS` /
:data:`CONSUMER_DIALECTS`, run by the shared :class:`..dialect.DialectExtractor`.
Matching happens downstream in :mod:`repowise.core.workspace.matching` on the
normalized ``data::<table>`` id, and a matched link renders as a ``db`` edge on
the Live System Map.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..base import select_files
from ..dialect import ContractDialect, DialectExtractor
from .ddl import DdlDialect
from .dialect import repo_embedded_engine
from .drizzle import DrizzleDialect
from .knex import KnexDialect
from .laravel import EloquentDialect, LaravelMigrationDialect, LaravelQueryDialect
from .mybatis import MyBatisDialect
from .names import normalize_table_name
from .orm_models import (
    ActiveRecordDialect,
    EfCoreDialect,
    JpaDialect,
    SqlAlchemyDjangoDialect,
)
from .prisma import PrismaDialect
from .sequelize import SequelizeDialect
from .sql_strings import SqlStringsDialect
from .typeorm import TypeOrmDialect

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from repowise.core.workspace.contracts import Contract

    from ..base import SourceFile

# Table-ownership recognisers (DDL + one per ORM family).
PROVIDER_DIALECTS: tuple[ContractDialect, ...] = (
    DdlDialect(),
    SqlAlchemyDjangoDialect(),
    JpaDialect(),
    EfCoreDialect(),
    ActiveRecordDialect(),
    EloquentDialect(),
    LaravelMigrationDialect(),
    PrismaDialect(),
    TypeOrmDialect(),
    SequelizeDialect(),
    DrizzleDialect(),
)

# Table-access recognisers.
# Knex reads both sides (its migrations and its query builder), so it is
# registered once, here.
CONSUMER_DIALECTS: tuple[ContractDialect, ...] = (
    SqlStringsDialect(),
    LaravelQueryDialect(),
    KnexDialect(),
    MyBatisDialect(),
)


class DataExtractor(DialectExtractor):
    """Extract table contracts from source files via registered dialects."""

    dialects = PROVIDER_DIALECTS + CONSUMER_DIALECTS

    def extract(
        self,
        repo_path: Path,
        repo_alias: str = "",
        exclude: Callable[[str], bool] | None = None,
        files: Sequence[SourceFile] | None = None,
    ) -> list[Contract]:
        """The repo's table contracts, each tagged with the repo's embedded engine.

        The engine test reads the files again only when the repo has a table.
        """
        from repowise.core.workspace.config import sql_dialects

        dialect = sql_dialects({"repo": repo_path})["repo"] or ""
        contracts = super().extract(repo_path, repo_alias, exclude, files, sql_dialect=dialect)
        if not contracts:
            return contracts
        selected = select_files(repo_path, self.source_extensions(), exclude, files)
        engine = repo_embedded_engine(content for _, _, content in selected)
        if engine:
            for c in contracts:
                c.meta.setdefault("embedded", engine)
        else:
            _tag_readers_of_embedded_tables(contracts)
        return contracts


def _tag_readers_of_embedded_tables(contracts: list[Contract]) -> None:
    """Tag a reader in a file that opens no database with its repo's embedded table's engine.

    A repo opens SQLite in one module and queries it from helpers, so those
    readers carry no tag of their own. When another file of the repo reads the
    same table from an embedded database and the repo declares the table on no
    server, the helpers read that file. A table the repo also declares on a
    server keeps the per-file tag: the name may mean either database.
    """
    engines: dict[str, str] = {}
    on_server: set[str] = set()
    for c in contracts:
        table = c.meta.get("table")
        engine = c.meta.get("embedded")
        if engine and c.role == "consumer":
            engines.setdefault(table, engine)
        elif c.role == "provider" and not engine:
            on_server.add(table)
    for c in contracts:
        table = c.meta.get("table")
        if c.role == "consumer" and table in engines and table not in on_server:
            c.meta.setdefault("embedded", engines[table])


__all__ = [
    "CONSUMER_DIALECTS",
    "PROVIDER_DIALECTS",
    "DataExtractor",
    "normalize_table_name",
]
