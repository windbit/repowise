"""Calls to a service the workspace does not hold must not link to a repo that shares a path.

Each rule is stated by what the evidence says, not by one repo's files: an unplaced
base is read from the file's other calls on it, sign-in and completion paths name no
service, and sample directories hold no providers.
"""

from __future__ import annotations

from datetime import UTC, datetime

from repowise.core.ingestion.models import FileInfo
from repowise.core.ingestion.parser import ASTParser
from repowise.core.workspace.contracts import Contract
from repowise.core.workspace.extractors.base import ScanContext
from repowise.core.workspace.extractors.http.dialect import build_consumer_contract
from repowise.core.workspace.extractors.http.index_clients import extract_consumers
from repowise.core.workspace.extractors.http.js_clients import JsClientsDialect
from repowise.core.workspace.extractors.http.paths import base_token_identifier
from repowise.core.workspace.matching import annotate_consumer_targets, run_matching
from repowise.core.workspace.repo_index import IndexedSymbol


def _contract(repo: str, role: str, contract_id: str, file_path: str = "x.ts", **meta) -> Contract:
    return Contract(
        repo=repo,
        contract_id=contract_id,
        contract_type="http",
        role=role,
        file_path=file_path,
        symbol_name="x",
        confidence=0.9,
        meta=dict(meta),
    )


def _call(repo: str, file_path: str, method: str, path: str, token: str | None = None, **meta) -> Contract:
    extra = {"base_stripped": True, "base_token": token} if token else {}
    return _contract(
        repo, "consumer", f"http::{method}::{path}", file_path, method=method, path=path, **extra, **meta
    )


def _links(contracts: list[Contract]) -> list[tuple[str, str]]:
    annotate_consumer_targets(contracts)
    return [(lk.consumer_file, lk.provider_repo) for lk in run_matching(contracts).links]


# --- matching -------------------------------------------------------------


def test_an_unplaced_base_whose_other_calls_meet_nothing_links_to_none() -> None:
    contracts = [
        _contract("hermes", "provider", "http::GET::/api/sessions", "web.py"),
        _call("console", "gate.py", "GET", "/api/sessions", "NEKO_URL"),
        _call("console", "gate.py", "POST", "/api/login", "NEKO_URL"),
        _call("console", "gate.py", "GET", "/api/room/screen", "NEKO_URL"),
    ]
    assert _links(contracts) == []


def test_an_unplaced_base_whose_calls_mostly_meet_routes_still_links() -> None:
    contracts = [
        _contract("orders", "provider", "http::GET::/orders", "routes.ts"),
        _contract("orders", "provider", "http::GET::/orders/{param}", "routes.ts"),
        _call("web", "api.ts", "GET", "/orders", "API_URL"),
        _call("web", "api.ts", "GET", "/orders/{param}", "API_URL"),
        _call("web", "api.ts", "GET", "/stats", "API_URL"),
    ]
    assert {provider for _, provider in _links(contracts)} == {"orders"}


def test_a_placed_base_needs_no_evidence_from_other_calls() -> None:
    contracts = [
        _contract("litellm", "provider", "http::POST::/guardrails/apply", "proxy.py"),
        _call("console", "mask.ts", "POST", "/guardrails/apply", "LITELLM_URL"),
        _call("console", "mask.ts", "POST", "/other", "LITELLM_URL"),
        _call("console", "mask.ts", "POST", "/another", "LITELLM_URL"),
    ]
    annotate_consumer_targets(contracts, {"litellm_url": "litellm"})
    links = run_matching(contracts).links
    assert [lk.provider_repo for lk in links] == ["litellm"]


def test_a_sign_in_path_on_an_unplaced_base_links_to_none() -> None:
    contracts = [
        _contract("gateway", "provider", "http::POST::/token", "oauth.py"),
        _contract("gateway", "provider", "http::POST::/login", "auth.py"),
        _call("avito", "client.ts", "POST", "/token", "AVITO_BASE_URL"),
        _call("console", "tg.ts", "POST", "/login", "loginBase"),
    ]
    assert _links(contracts) == []


def test_a_sign_in_path_on_a_relative_call_still_links() -> None:
    contracts = [
        _contract("api", "provider", "http::POST::/api/auth/login", "auth.py"),
        _contract("web", "consumer", "http::POST::/api/auth/login", "login.ts", method="POST"),
    ]
    assert _links(contracts) == [("login.ts", "api")]


def test_a_sign_in_path_on_a_placed_base_still_links() -> None:
    contracts = [
        _contract("api", "provider", "http::POST::/login", "auth.py"),
        _call("web", "login.ts", "POST", "/login", "AUTH_URL"),
    ]
    annotate_consumer_targets(contracts, {"auth_url": "api"})
    assert [lk.provider_repo for lk in run_matching(contracts).links] == ["api"]


def test_a_base_named_after_the_provider_repo_places_the_call() -> None:
    contracts = [
        _contract("agentek-litellm", "provider", "http::POST::/embeddings", "proxy.py"),
        _call("kb", "search.py", "POST", "/embeddings", "LITELLM_API_BASE"),
        _call("kb", "search.py", "POST", "/health-x", "LITELLM_API_BASE"),
        _call("kb", "search.py", "POST", "/other", "LITELLM_API_BASE"),
    ]
    assert _links(contracts) == [("search.py", "agentek-litellm")]


def test_a_completion_path_on_an_unresolved_host_links_to_none() -> None:
    contracts = [
        _contract("proxy", "provider", "http::POST::/v1/chat/completions", "server.py"),
        _call("runtime", "wake.py", "POST", "/v1/chat/completions", "host"),
    ]
    assert _links(contracts) == []


def test_a_route_in_a_sample_directory_is_no_provider() -> None:
    contracts = [
        _contract("proxy", "provider", "http::POST::/chat/completions", "cookbook/server/main.py"),
        _call("bot", "agent.py", "POST", "/chat/completions", "agent_api_url"),
    ]
    assert _links(contracts) == []


def test_a_resource_path_on_an_unplaced_base_still_links() -> None:
    contracts = [
        _contract("orders", "provider", "http::GET::/orders", "routes.ts"),
        _call("web", "api.ts", "GET", "/orders", "API_URL"),
    ]
    assert _links(contracts) == [("api.ts", "orders")]


# --- extraction -----------------------------------------------------------


def test_a_called_base_is_named_by_the_function_not_its_argument() -> None:
    assert base_token_identifier("accountOrigin(origin)") == "accountOrigin"
    assert base_token_identifier("loginBase()") == "loginBase"
    assert base_token_identifier("os.environ.get('USERS_URL')") == "USERS_URL"
    assert base_token_identifier("process.env.API_BASE") == "API_BASE"
    assert base_token_identifier("settings.agent_api_url") == "agent_api_url"


def _regex_calls(path: str, source: str) -> list[Contract]:
    ctx = ScanContext("repo", path, "." + path.rsplit(".", 1)[1], source, {})
    return JsClientsDialect().extract(ctx)


def test_a_call_on_a_called_base_keeps_the_function_as_its_base() -> None:
    source = "export async function read(origin) { return fetch(`${accountOrigin(origin)}/api/v4/account`); }\n"
    (contract,) = _regex_calls("src/amo.ts", source)
    assert contract.meta["base_token"] == "accountOrigin"


def test_a_url_whose_host_is_built_at_run_time_is_an_unplaced_base() -> None:
    ctx = ScanContext("repo", "wake.py", ".py", "", {})
    contract = build_consumer_contract(
        ctx, method="POST", url="http://${host}:${port}/v1/chat/completions", client="aiohttp"
    )
    assert contract is not None
    assert contract.meta["base_token"] == "host"
    assert "host" not in contract.meta


def test_a_literal_host_with_a_port_hole_keeps_its_host() -> None:
    ctx = ScanContext("repo", "a.py", ".py", "", {})
    contract = build_consumer_contract(ctx, method="GET", url="http://backend:${PORT}/users", client="httpx")
    assert contract is not None
    assert contract.meta["host"] == "backend"


def test_a_wrapper_that_concatenates_its_base_hands_it_to_the_call() -> None:
    source = (
        "const BASE = `http://127.0.0.1:${process.env.PORT || 7456}`;\n"
        "async function api(path, init) {\n"
        "  const res = await fetch(BASE + path, init);\n"
        "  return res.json();\n"
        "}\n"
        "async function sync() { return api('/api/projects'); }\n"
    )
    path = "sync.mjs"
    info = FileInfo(
        path=path,
        abs_path="/fake/" + path,
        language="javascript",
        size_bytes=len(source),
        git_hash="",
        last_modified=datetime.now(UTC),
        is_test=False,
        is_config=False,
        is_api_contract=False,
        is_entry_point=False,
    )
    symbols = [
        IndexedSymbol(
            symbol_id=s.id,
            name=s.name,
            qualified_name=s.qualified_name,
            kind=s.kind,
            signature=s.signature,
            file_path=path,
            start_line=s.start_line,
            end_line=s.end_line,
            visibility=s.visibility,
        )
        for s in ASTParser().parse_file(info, source.encode()).symbols
    ]
    contracts, _ = extract_consumers(ScanContext("repo", path, ".mjs", source, {}), symbols)
    assert [(c.contract_id, c.meta.get("base_token")) for c in contracts] == [
        ("http::GET::/api/projects", "BASE")
    ]


def test_a_python_wrapper_that_prefixes_its_base_hands_it_to_the_call() -> None:
    source = (
        "import aiohttp\n"
        "NEKO_URL = 'x'\n"
        "async def neko_call(path, method='POST'):\n"
        "    async with aiohttp.ClientSession() as session:\n"
        "        async with session.request(method, f\"{NEKO_URL}{path}\") as response:\n"
        "            return await response.json()\n"
        "async def sessions():\n"
        "    return await neko_call('/api/sessions', method='GET')\n"
    )
    path = "gate.py"
    info = FileInfo(
        path=path,
        abs_path="/fake/" + path,
        language="python",
        size_bytes=len(source),
        git_hash="",
        last_modified=datetime.now(UTC),
        is_test=False,
        is_config=False,
        is_api_contract=False,
        is_entry_point=False,
    )
    symbols = [
        IndexedSymbol(
            symbol_id=s.id,
            name=s.name,
            qualified_name=s.qualified_name,
            kind=s.kind,
            signature=s.signature,
            file_path=path,
            start_line=s.start_line,
            end_line=s.end_line,
            visibility=s.visibility,
        )
        for s in ASTParser().parse_file(info, source.encode()).symbols
    ]
    contracts, _ = extract_consumers(ScanContext("repo", path, ".py", source, {}), symbols)
    assert [(c.contract_id, c.meta.get("base_token")) for c in contracts] == [
        ("http::GET::/api/sessions", "NEKO_URL")
    ]


def test_a_python_wrapper_with_a_fixed_mount_keeps_the_router_relative_path() -> None:
    from repowise.core.workspace.extractors.http.index_clients import _python_url_prefixes

    assert not _python_url_prefixes('session.post(f"{API_URL}/api/browser{path}")', 'path')
