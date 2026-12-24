"""Data matching: which database a table name in two repos belongs to.

A table name says little about the database: two repos that each migrate
``users`` run two databases, and a repo that reads ``users`` reads the one its
own service declares. :func:`table_pass` places each reader on the one
database its evidence names. A service that only *models* a table (an ORM
class, no migration) while another service defines its schema reads that
service's table all the same, and no consumer row says so:
:func:`shared_table_pass` links them.
"""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from repowise.core.workspace.contracts import normalize_contract_id
from repowise.core.workspace.origins import LinkStrategy

from .common import internal

if TYPE_CHECKING:
    from repowise.core.workspace.contracts import Contract

    from .common import MatchState

# How strongly a declaration claims a table: creating its schema, evolving it,
# or only modelling it.
_SCHEMA_RANK = {"create": 0, "alter": 1}
_MODEL_RANK = 2


def _rank(c: Contract) -> tuple[int, str, int]:
    return (_SCHEMA_RANK.get(c.meta.get("schema", ""), _MODEL_RANK), c.file_path, c.line or 0)


def _defines_schema(provider: Contract) -> bool:
    return provider.meta.get("schema", "") in _SCHEMA_RANK


def is_deferred(consumer: Contract) -> bool:
    """Every data consumer waits for :func:`table_pass`: the exact pass links by name alone."""
    return True


def reads_own_database(consumer: Contract) -> bool:
    """A reader whose own service defines the table reads that one and no other repo's."""
    return True


def accepts(provider: Contract, consumer: Contract) -> bool:
    """Whether *consumer* can read *provider*'s table.

    A table on an embedded database (SQLite) lives in a file its own repo
    opens, so no other repo reads it or declares it: when either side is
    embedded, two repos sharing a table name have two databases. Within one
    repo the name still links.
    """
    embedded = consumer.meta.get("embedded") or provider.meta.get("embedded")
    return not embedded or provider.repo == consumer.repo


def _reads_by_file(consumers: list[Contract]) -> dict[tuple[str, str], set[str]]:
    """The table ids each file reads, by ``(repo, file)``."""
    reads: dict[tuple[str, str], set[str]] = defaultdict(set)
    for consumer in consumers:
        if consumer.contract_type == "data":
            reads[(consumer.repo, consumer.file_path)].add(
                normalize_contract_id(consumer.contract_id)
            )
    return reads


def _repo_by_sibling_tables(
    repos: set[str],
    consumer: Contract,
    siblings: set[str],
    provider_index: dict[str, list[Contract]],
) -> str | None:
    """The one repo of *repos* declaring the most of the other tables *consumer*'s file reads.

    A file queries one database, so the tables it reads together tell which
    repo's schema it means. Needs a strict lead: a file reading only the
    ambiguous table, or reading tables every candidate declares, names none.
    """
    scores = {
        repo: sum(
            any(p.repo == repo and accepts(p, consumer) for p in provider_index.get(table, ()))
            for table in siblings
        )
        for repo in repos
    }
    ranked = sorted(scores.values(), reverse=True)
    if ranked[0] == 0 or ranked[0] == ranked[1]:
        return None
    return max(scores, key=lambda repo: scores[repo])


def _one_database(
    servers: list[Contract],
    consumer: Contract,
    siblings: set[str],
    provider_index: dict[str, list[Contract]],
) -> list[Contract] | None:
    """The declarations of the one database *consumer* reads, or ``None`` when it names none.

    Repos that define the schema are the databases; a repo that only models the
    table belongs to the single definer (the shared-table case). Several
    definers, or several repos with no definer, are several databases.
    """
    repos = {p.repo for p in servers}
    definers = {p.repo for p in servers if _defines_schema(p)}
    databases = definers or repos
    if len(databases) < 2 or len(definers) == 1:
        return servers
    chosen = _repo_by_sibling_tables(databases, consumer, siblings, provider_index)
    if chosen is None:
        return None
    return [p for p in servers if p.repo == chosen]


def table_pass(state: MatchState) -> None:
    """Link each reader to the declarations of the table it reads, on one database.

    A reader whose own service defines the table reads it and links to no other
    repo. Otherwise it links to every declaration of one database; when two
    repos define the table and the reader's file reads no other table that
    tells them apart, it links to none (:meth:`.common.MatchState.refuse`).
    """
    reads = _reads_by_file(state.consumers)
    for consumer in state.unmatched("data"):
        key = normalize_contract_id(consumer.contract_id)
        candidates = state.provider_index.get(key, [])
        own = [p for p in candidates if internal(p, consumer)]
        if own:
            state.mark_served(consumer)
            if any(_defines_schema(p) for p in own):
                continue
        servers = [p for p in candidates if p not in own and accepts(p, consumer)]
        if not servers:
            continue
        siblings = reads[(consumer.repo, consumer.file_path)] - {key}
        chosen = _one_database(servers, consumer, siblings, state.provider_index)
        if chosen is None:
            state.refuse(consumer)
            continue
        for provider in chosen:
            state.add(consumer, provider, LinkStrategy.EXACT_ID)


def shared_table_pass(state: MatchState) -> None:
    """Link each service that only models a table to the one defining its schema.

    Only when exactly one service defines it (a migration or DDL creating or
    altering it): two services that each migrate ``users`` are far more often
    two apps with their own databases than one shared table, and two services
    that only model a table say nothing about whose it is. Each modelling
    service is linked once, from its first model to the owner's strongest
    declaration.
    """
    for key, providers in state.provider_index.items():
        if not key.startswith("data::"):
            continue
        by_service: dict[tuple[str, str | None], list[Contract]] = defaultdict(list)
        for p in providers:
            by_service[(p.repo, p.service)].append(p)
        if len(by_service) < 2:
            continue
        best = [min(group, key=_rank) for group in by_service.values()]
        owners = [c for c in best if _rank(c)[0] < _MODEL_RANK]
        if len(owners) != 1:
            continue
        owner = owners[0]
        for other in best:
            if other is not owner and not internal(owner, other) and accepts(owner, other):
                state.add(other, owner, LinkStrategy.SHARED_TABLE)


def qualified_table_pass(state: MatchState) -> None:
    """Link a schema-qualified consumer the exact pass missed to a bare table name.

    One side of a workspace can qualify where the other does not: a migration
    or ORM records ``owners`` while another repo's SQL reads ``core.owners``.
    The bare name is the same table only when exactly one repo declares it:
    two repos with ``owners`` are two tables far more often than one, the same
    uniqueness rule :func:`shared_table_pass` applies to declarations. Only
    consumers no provider claimed are tried, and the link is ``exact_id`` for
    the reason the gRPC matcher folds a qualified service name onto its bare
    one: under the uniqueness rule the two spellings are one table.
    """
    for consumer in state.unmatched("data"):
        own = normalize_contract_id(consumer.contract_id)
        if not own.startswith("data::"):
            continue
        schema, dot, bare = own[len("data::") :].partition(".")
        if not dot or not schema or not bare:
            continue
        providers = state.provider_index.get(f"data::{bare}", [])
        if len({p.repo for p in providers}) != 1:
            continue
        for provider in providers:
            if internal(provider, consumer) or not accepts(provider, consumer):
                continue
            state.add(consumer, provider, LinkStrategy.EXACT_ID)
