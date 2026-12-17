"""Tests for the GraphQL integration module and JSON parameter type."""

from __future__ import annotations

import http.server
import json
import threading
import typing as t

import pytest

import click
from click.graphql import graphql_options
from click.graphql import GraphQLClient
from click.graphql import GraphQLError
from click.graphql import GraphQLResponse
from click.graphql import pass_graphql_client
from click.testing import CliRunner

pytestmark = pytest.mark.filterwarnings("ignore::ResourceWarning")

# ---------------------------------------------------------------------------
# JSON ParamType tests
# ---------------------------------------------------------------------------


class TestJSONParamType:
    def test_valid_object(self) -> None:
        result = click.JSON.convert('{"key": "value"}', None, None)
        assert result == {"key": "value"}

    def test_valid_array(self) -> None:
        result = click.JSON.convert("[1, 2, 3]", None, None)
        assert result == [1, 2, 3]

    def test_valid_nested(self) -> None:
        result = click.JSON.convert('{"a": {"b": [1, 2]}}', None, None)
        assert result == {"a": {"b": [1, 2]}}

    def test_passthrough_dict(self) -> None:
        data = {"already": "parsed"}
        result = click.JSON.convert(data, None, None)
        assert result is data

    def test_passthrough_list(self) -> None:
        data = [1, 2, 3]
        result = click.JSON.convert(data, None, None)
        assert result is data

    def test_invalid_json(self) -> None:
        with pytest.raises(click.BadParameter, match="not valid JSON"):
            click.JSON.convert("not json", None, None)

    def test_repr(self) -> None:
        assert repr(click.JSON) == "JSON"

    def test_name(self) -> None:
        assert click.JSON.name == "json"

    def test_passthrough_int(self) -> None:
        result = click.JSON.convert(42, None, None)
        assert result == 42

    def test_passthrough_float(self) -> None:
        result = click.JSON.convert(3.14, None, None)
        assert result == 3.14

    def test_passthrough_bool(self) -> None:
        result = click.JSON.convert(True, None, None)
        assert result is True

    def test_passthrough_none(self) -> None:
        result = click.JSON.convert(None, None, None)
        assert result is None

    def test_option_with_json_type(self, runner: CliRunner) -> None:
        @click.command()
        @click.option("--data", type=click.JSON)
        def cli(data: t.Any) -> None:
            click.echo(f"type={type(data).__name__}")
            click.echo(f"value={data}")

        result = runner.invoke(cli, ["--data", '{"x": 1}'])
        assert result.exit_code == 0
        assert "type=dict" in result.output
        assert "value={'x': 1}" in result.output


# ---------------------------------------------------------------------------
# GraphQLResponse tests
# ---------------------------------------------------------------------------


class TestGraphQLResponse:
    def test_no_errors(self) -> None:
        resp = GraphQLResponse(data={"viewer": {"login": "test"}}, errors=None)
        assert resp.data == {"viewer": {"login": "test"}}
        assert not resp.has_errors
        assert resp.status_code == 200

    def test_with_errors(self) -> None:
        errors = [{"message": "Not found"}]
        resp = GraphQLResponse(data=None, errors=errors)
        assert resp.has_errors
        assert resp.errors == errors

    def test_raise_for_errors(self) -> None:
        errors = [
            {
                "message": "Syntax error",
                "locations": [{"line": 1, "column": 5}],
            }
        ]
        resp = GraphQLResponse(data=None, errors=errors)
        with pytest.raises(GraphQLError) as exc_info:
            resp.raise_for_errors()
        assert "Syntax error" in exc_info.value.message
        assert "line 1, column 5" in exc_info.value.message
        assert exc_info.value.response is resp

    def test_raise_for_errors_no_errors(self) -> None:
        resp = GraphQLResponse(data={"ok": True}, errors=None)
        resp.raise_for_errors()  # should not raise

    def test_extensions(self) -> None:
        resp = GraphQLResponse(
            data=None,
            errors=None,
            extensions={"tracing": {"duration": 123}},
        )
        assert resp.extensions == {"tracing": {"duration": 123}}

    def test_repr(self) -> None:
        resp = GraphQLResponse(data=None, errors=None, status_code=200)
        assert "200" in repr(resp)
        assert "has_errors=False" in repr(resp)


# ---------------------------------------------------------------------------
# GraphQLError tests
# ---------------------------------------------------------------------------


class TestGraphQLError:
    def test_is_click_exception(self) -> None:
        err = GraphQLError("something went wrong")
        assert isinstance(err, click.ClickException)

    def test_errors_list(self) -> None:
        errors = [{"message": "bad"}]
        err = GraphQLError("bad", errors=errors)
        assert err.errors == errors

    def test_response_attached(self) -> None:
        resp = GraphQLResponse(data=None, errors=[{"message": "x"}])
        err = GraphQLError("x", response=resp)
        assert err.response is resp


# ---------------------------------------------------------------------------
# Fake HTTP server for integration tests
# ---------------------------------------------------------------------------


class _GraphQLHandler(http.server.BaseHTTPRequestHandler):
    """Minimal GraphQL-like HTTP handler for testing."""

    response_data: t.ClassVar[dict[str, t.Any]] = {
        "data": {"__typename": "Query"}
    }
    response_status: t.ClassVar[int] = 200

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8"))

        # Store the received request for assertions
        self.server.last_request = body  # type: ignore[attr-defined]
        self.server.last_headers = dict(self.headers)  # type: ignore[attr-defined]

        payload = json.dumps(self.response_data).encode("utf-8")
        self.send_response(self.response_status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: t.Any) -> None:
        pass  # silence logs during tests


@pytest.fixture()
def graphql_server() -> t.Iterator[tuple[str, http.server.HTTPServer]]:
    """Start a local HTTP server that mimics a GraphQL endpoint."""
    import gc

    server = http.server.HTTPServer(("127.0.0.1", 0), _GraphQLHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/graphql", server
    finally:
        server.shutdown()
        server.server_close()
        gc.collect()


# ---------------------------------------------------------------------------
# GraphQLClient tests
# ---------------------------------------------------------------------------


class TestGraphQLClient:
    def test_execute_simple_query(
        self, graphql_server: tuple[str, http.server.HTTPServer]
    ) -> None:
        url, server = graphql_server
        client = GraphQLClient(endpoint=url)
        resp = client.execute("{ __typename }")
        assert resp.data == {"__typename": "Query"}
        assert not resp.has_errors
        assert server.last_request["query"] == "{ __typename }"  # type: ignore[attr-defined]

    def test_execute_with_variables(
        self, graphql_server: tuple[str, http.server.HTTPServer]
    ) -> None:
        url, server = graphql_server
        client = GraphQLClient(endpoint=url)
        variables = {"id": "123"}
        client.execute("query($id: ID!) { node(id: $id) { id } }", variables=variables)
        assert server.last_request["variables"] == variables  # type: ignore[attr-defined]

    def test_execute_with_operation_name(
        self, graphql_server: tuple[str, http.server.HTTPServer]
    ) -> None:
        url, server = graphql_server
        client = GraphQLClient(endpoint=url)
        client.execute(
            "query GetNode { __typename }",
            operation_name="GetNode",
        )
        assert server.last_request["operationName"] == "GetNode"  # type: ignore[attr-defined]

    def test_custom_headers(
        self, graphql_server: tuple[str, http.server.HTTPServer]
    ) -> None:
        url, server = graphql_server
        client = GraphQLClient(
            endpoint=url, headers={"X-Custom": "test-value"}
        )
        client.execute("{ __typename }")
        assert server.last_headers["X-Custom"] == "test-value"  # type: ignore[attr-defined]

    def test_content_type_header(
        self, graphql_server: tuple[str, http.server.HTTPServer]
    ) -> None:
        url, server = graphql_server
        client = GraphQLClient(endpoint=url)
        client.execute("{ __typename }")
        assert "application/json" in server.last_headers["Content-Type"]  # type: ignore[attr-defined]

    def test_error_response(
        self, graphql_server: tuple[str, http.server.HTTPServer]
    ) -> None:
        url, _ = graphql_server
        _GraphQLHandler.response_data = {
            "data": None,
            "errors": [{"message": "Field not found"}],
        }
        try:
            client = GraphQLClient(endpoint=url)
            resp = client.execute("{ badField }")
            assert resp.has_errors
            assert resp.errors is not None
            assert resp.errors[0]["message"] == "Field not found"
        finally:
            _GraphQLHandler.response_data = {
                "data": {"__typename": "Query"}
            }

    def test_http_error_with_json_body(
        self, graphql_server: tuple[str, http.server.HTTPServer]
    ) -> None:
        url, _ = graphql_server
        _GraphQLHandler.response_status = 400
        _GraphQLHandler.response_data = {
            "errors": [{"message": "Bad request"}],
        }
        try:
            client = GraphQLClient(endpoint=url)
            resp = client.execute("{ invalid }")
            assert resp.status_code == 400
            assert resp.has_errors
        finally:
            _GraphQLHandler.response_status = 200
            _GraphQLHandler.response_data = {
                "data": {"__typename": "Query"}
            }

    def test_connection_error(self) -> None:
        client = GraphQLClient(endpoint="http://127.0.0.1:1/graphql")
        with pytest.raises(GraphQLError, match="Request failed"):
            client.execute("{ __typename }")

    def test_repr(self) -> None:
        client = GraphQLClient(endpoint="http://example.com/graphql")
        assert "example.com" in repr(client)


# ---------------------------------------------------------------------------
# Decorator / CLI integration tests
# ---------------------------------------------------------------------------


class TestGraphQLOptions:
    def test_graphql_options_creates_client(
        self,
        runner: CliRunner,
        graphql_server: tuple[str, http.server.HTTPServer],
    ) -> None:
        url, _ = graphql_server

        @click.command()
        @graphql_options
        @click.pass_context
        def cli(ctx: click.Context) -> None:
            assert isinstance(ctx.obj, GraphQLClient)
            click.echo("ok")

        result = runner.invoke(cli, ["--endpoint", url])
        assert result.exit_code == 0
        assert "ok" in result.output

    def test_graphql_options_requires_endpoint(
        self,
        runner: CliRunner,
    ) -> None:
        @click.command()
        @graphql_options
        def cli() -> None:
            pass

        result = runner.invoke(cli, [])
        assert result.exit_code != 0
        output_lower = result.output.lower()
        assert "endpoint" in output_lower or "required" in output_lower

    def test_graphql_options_with_headers(
        self,
        runner: CliRunner,
        graphql_server: tuple[str, http.server.HTTPServer],
    ) -> None:
        url, server = graphql_server

        @click.command()
        @graphql_options
        @click.pass_context
        def cli(ctx: click.Context) -> None:
            client = ctx.obj
            assert isinstance(client, GraphQLClient)
            assert client.headers.get("X-Foo") == "bar"
            click.echo("ok")

        result = runner.invoke(cli, ["--endpoint", url, "-H", "X-Foo:bar"])
        assert result.exit_code == 0
        assert "ok" in result.output

    def test_graphql_options_invalid_header(
        self,
        runner: CliRunner,
    ) -> None:
        @click.command()
        @graphql_options
        def cli() -> None:
            pass

        result = runner.invoke(
            cli, ["--endpoint", "http://localhost/graphql", "-H", "nocolon"]
        )
        assert result.exit_code != 0

    def test_graphql_options_with_auth_token(
        self,
        runner: CliRunner,
        graphql_server: tuple[str, http.server.HTTPServer],
    ) -> None:
        url, _ = graphql_server

        @click.command()
        @graphql_options
        @click.pass_context
        def cli(ctx: click.Context) -> None:
            client = ctx.obj
            assert isinstance(client, GraphQLClient)
            assert client.headers["Authorization"] == "Bearer my-token"
            click.echo("ok")

        result = runner.invoke(
            cli, ["--endpoint", url, "--auth-token", "my-token"]
        )
        assert result.exit_code == 0
        assert "ok" in result.output


    def test_graphql_options_preserves_composed_params(
        self,
        runner: CliRunner,
        graphql_server: tuple[str, http.server.HTTPServer],
    ) -> None:
        url, _ = graphql_server

        @click.command()
        @graphql_options
        @click.option("--extra", default="hello")
        @click.pass_context
        def cli(ctx: click.Context, extra: str) -> None:
            assert isinstance(ctx.obj, GraphQLClient)
            click.echo(f"extra={extra}")

        result = runner.invoke(
            cli, ["--endpoint", url, "--extra", "world"]
        )
        assert result.exit_code == 0
        assert "extra=world" in result.output


class TestPassGraphQLClient:
    def test_pass_client(
        self,
        runner: CliRunner,
        graphql_server: tuple[str, http.server.HTTPServer],
    ) -> None:
        url, _ = graphql_server

        @click.group()
        @graphql_options
        def cli() -> None:
            pass

        @cli.command()
        @pass_graphql_client
        def status(client: GraphQLClient) -> None:
            resp = client.execute("{ __typename }")
            click.echo(json.dumps(resp.data))

        result = runner.invoke(cli, ["--endpoint", url, "status"])
        assert result.exit_code == 0
        assert "__typename" in result.output

    def test_pass_client_missing(self, runner: CliRunner) -> None:
        @click.command()
        @pass_graphql_client
        def cli(client: GraphQLClient) -> None:
            click.echo("should not reach here")

        result = runner.invoke(cli, [])
        assert result.exit_code != 0


# ---------------------------------------------------------------------------
# End-to-end integration test
# ---------------------------------------------------------------------------


class TestEndToEnd:
    def test_full_workflow(
        self,
        runner: CliRunner,
        graphql_server: tuple[str, http.server.HTTPServer],
    ) -> None:
        url, _ = graphql_server

        @click.group()
        @graphql_options
        def cli() -> None:
            pass

        @cli.command()
        @click.argument("query")
        @click.option("--variables", "-v", type=click.JSON, default=None)
        @pass_graphql_client
        def query(client: GraphQLClient, query: str, variables: t.Any) -> None:
            resp = client.execute(query, variables=variables)
            if resp.has_errors:
                raise GraphQLError("Query failed", errors=resp.errors)
            click.echo(json.dumps(resp.data))

        result = runner.invoke(
            cli,
            ["--endpoint", url, "query", "{ __typename }"],
        )
        assert result.exit_code == 0
        assert "__typename" in result.output

    def test_full_workflow_with_variables(
        self,
        runner: CliRunner,
        graphql_server: tuple[str, http.server.HTTPServer],
    ) -> None:
        url, server = graphql_server

        @click.group()
        @graphql_options
        def cli() -> None:
            pass

        @cli.command()
        @click.argument("query")
        @click.option("--variables", "-v", type=click.JSON, default=None)
        @pass_graphql_client
        def query(client: GraphQLClient, query: str, variables: t.Any) -> None:
            resp = client.execute(query, variables=variables)
            click.echo(json.dumps(resp.data))

        result = runner.invoke(
            cli,
            [
                "--endpoint",
                url,
                "query",
                "query($id: ID!) { node(id: $id) { id } }",
                "-v",
                '{"id": "abc"}',
            ],
        )
        assert result.exit_code == 0
        assert server.last_request["variables"] == {"id": "abc"}  # type: ignore[attr-defined]
