"""Support for building CLI tools that interact with GraphQL APIs.

Provides a :class:`GraphQLClient` for executing queries and mutations,
a :class:`GraphQLResponse` container for results, helper decorators for
wiring endpoint configuration into Click commands, and a
:func:`pass_graphql_client` decorator for injecting the client into
callbacks.

Example usage::

    import click
    from click.graphql import GraphQLClient, graphql_options, pass_graphql_client

    @click.group()
    @graphql_options
    @click.pass_context
    def cli(ctx, endpoint, header, auth_token):
        headers = dict(h.split(":", 1) for h in header)
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"
        ctx.obj = GraphQLClient(endpoint=endpoint, headers=headers)

    @cli.command()
    @click.argument("query")
    @pass_graphql_client
    def query(client, query):
        response = client.execute(query)
        click.echo(response.data)

.. versionadded:: 8.3
"""

from __future__ import annotations

import typing as t
from functools import update_wrapper

from .exceptions import ClickException
from .globals import get_current_context

if t.TYPE_CHECKING:
    import typing_extensions as te


    P = te.ParamSpec("P")

R = t.TypeVar("R")


class GraphQLError(ClickException):
    """Raised when a GraphQL request fails or returns errors.

    :param message: Human-readable description of the problem.
    :param errors: The list of error objects returned by the server, if any.
    :param response: The full :class:`GraphQLResponse`, if available.

    .. versionadded:: 8.3
    """

    def __init__(
        self,
        message: str,
        errors: list[dict[str, t.Any]] | None = None,
        response: GraphQLResponse | None = None,
    ) -> None:
        super().__init__(message)
        self.errors = errors or []
        self.response = response


class GraphQLResponse:
    """Container for a GraphQL response.

    :param data: The ``"data"`` portion of the response, or ``None``.
    :param errors: A list of error objects, or ``None``.
    :param extensions: The ``"extensions"`` portion of the response, or ``None``.
    :param status_code: The HTTP status code.

    .. versionadded:: 8.3
    """

    def __init__(
        self,
        data: dict[str, t.Any] | None,
        errors: list[dict[str, t.Any]] | None,
        extensions: dict[str, t.Any] | None = None,
        status_code: int = 200,
    ) -> None:
        self.data = data
        self.errors = errors
        self.extensions = extensions
        self.status_code = status_code

    @property
    def has_errors(self) -> bool:
        """``True`` if the response contains any errors."""
        return bool(self.errors)

    def raise_for_errors(self) -> None:
        """Raise :class:`GraphQLError` if the response contains errors.

        .. versionadded:: 8.3
        """
        if self.errors:
            messages = []
            for err in self.errors:
                msg = err.get("message", "Unknown error")
                locations = err.get("locations")
                if locations:
                    loc_strs = [
                        f"line {loc['line']}, column {loc['column']}"
                        for loc in locations
                    ]
                    msg = f"{msg} ({'; '.join(loc_strs)})"
                messages.append(msg)
            raise GraphQLError(
                "; ".join(messages), errors=self.errors, response=self
            )

    def __repr__(self) -> str:
        return (
            f"GraphQLResponse(status_code={self.status_code},"
            f" has_errors={self.has_errors})"
        )


class GraphQLClient:
    """A minimal GraphQL client that sends queries over HTTP using
    :mod:`urllib`.

    :param endpoint: The URL of the GraphQL API.
    :param headers: Optional HTTP headers to include in every request.
    :param timeout: Request timeout in seconds.  Defaults to ``30``.

    Example::

        client = GraphQLClient("https://api.example.com/graphql")
        response = client.execute(
            "query { viewer { login } }",
        )
        print(response.data)

    .. versionadded:: 8.3
    """

    def __init__(
        self,
        endpoint: str,
        headers: dict[str, str] | None = None,
        timeout: float = 30,
    ) -> None:
        self.endpoint = endpoint
        self.headers: dict[str, str] = {"Content-Type": "application/json"}
        if headers:
            self.headers.update(headers)
        self.timeout = timeout

    def execute(
        self,
        query: str,
        variables: dict[str, t.Any] | None = None,
        operation_name: str | None = None,
    ) -> GraphQLResponse:
        """Execute a GraphQL query or mutation.

        :param query: The GraphQL query/mutation string.
        :param variables: Optional mapping of variable values.
        :param operation_name: Optional operation name when the document
            contains multiple operations.
        :return: A :class:`GraphQLResponse`.
        :raises GraphQLError: If the HTTP request fails.

        .. versionadded:: 8.3
        """
        import json
        import urllib.error
        import urllib.request

        payload: dict[str, t.Any] = {"query": query}
        if variables is not None:
            payload["variables"] = variables
        if operation_name is not None:
            payload["operationName"] = operation_name

        data = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.endpoint,
            data=data,
            headers=self.headers,
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                return GraphQLResponse(
                    data=body.get("data"),
                    errors=body.get("errors"),
                    extensions=body.get("extensions"),
                    status_code=resp.status,
                )
        except urllib.error.HTTPError as exc:
            try:
                error_body = json.loads(exc.read().decode("utf-8"))
                return GraphQLResponse(
                    data=error_body.get("data"),
                    errors=error_body.get("errors"),
                    extensions=error_body.get("extensions"),
                    status_code=exc.code,
                )
            except (json.JSONDecodeError, OSError):
                raise GraphQLError(
                    f"HTTP {exc.code}: {exc.reason}"
                ) from exc
        except urllib.error.URLError as exc:
            raise GraphQLError(f"Request failed: {exc.reason}") from exc
        except OSError as exc:
            raise GraphQLError(f"Request failed: {exc}") from exc

    def __repr__(self) -> str:
        return f"GraphQLClient(endpoint={self.endpoint!r})"


def pass_graphql_client(
    f: t.Callable[te.Concatenate[GraphQLClient, P], R],
) -> t.Callable[P, R]:
    """Decorator that passes the :class:`GraphQLClient` stored on the
    Click context object (``ctx.obj``) as the first argument to the
    decorated function.

    The client should be stored on :attr:`Context.obj` by a parent
    group, typically using :func:`graphql_options`.

    Example::

        @cli.command()
        @pass_graphql_client
        def status(client):
            resp = client.execute("{ __typename }")
            click.echo(resp.data)

    .. versionadded:: 8.3
    """

    def new_func(*args: P.args, **kwargs: P.kwargs) -> R:
        ctx = get_current_context()
        obj: GraphQLClient | None = ctx.meta.get("graphql_client")
        if obj is None:
            obj = ctx.find_object(GraphQLClient)
        if obj is None and isinstance(ctx.obj, GraphQLClient):
            obj = ctx.obj
        if obj is None:
            raise RuntimeError(
                "No GraphQLClient found on the Click context. "
                "Use 'graphql_options' on a parent group to configure one."
            )
        return ctx.invoke(f, obj, *args, **kwargs)

    return update_wrapper(new_func, f)


def graphql_options(f: t.Callable[..., t.Any]) -> t.Callable[..., t.Any]:
    """Decorator that adds common GraphQL options to a command or group:

    - ``--endpoint`` / ``-e``: The GraphQL API URL (required).
    - ``--header`` / ``-H``: Repeatable HTTP headers in ``Key:Value`` format.
    - ``--auth-token``: Bearer token, also read from the
      ``GRAPHQL_AUTH_TOKEN`` environment variable.
    - ``--timeout``: Request timeout in seconds (default ``30``).

    When applied to a group callback, the decorator automatically
    creates a :class:`GraphQLClient` and stores it on ``ctx.obj`` so
    that subcommands can use :func:`pass_graphql_client`.

    Example::

        @click.group()
        @graphql_options
        @click.pass_context
        def cli(ctx, endpoint, header, auth_token, timeout):
            pass  # client is already on ctx.obj

    .. versionadded:: 8.3
    """
    from .decorators import option

    @option(
        "--endpoint",
        "-e",
        required=True,
        envvar="GRAPHQL_ENDPOINT",
        help="GraphQL API endpoint URL.",
    )
    @option(
        "--header",
        "-H",
        multiple=True,
        help="HTTP header in 'Key:Value' format. Can be repeated.",
    )
    @option(
        "--auth-token",
        default=None,
        envvar="GRAPHQL_AUTH_TOKEN",
        help="Bearer authentication token.",
    )
    @option(
        "--timeout",
        default=30.0,
        type=float,
        help="Request timeout in seconds.",
        show_default=True,
    )
    def wrapper(
        *args: t.Any,
        endpoint: str,
        header: tuple[str, ...],
        auth_token: str | None,
        timeout: float,
        **kwargs: t.Any,
    ) -> t.Any:
        ctx = get_current_context()
        headers: dict[str, str] = {}
        for h in header:
            if ":" not in h:
                raise ClickException(
                    f"Invalid header format: {h!r}. Expected 'Key:Value'."
                )
            key, _, value = h.partition(":")
            headers[key.strip()] = value.strip()
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"
        client = GraphQLClient(
            endpoint=endpoint, headers=headers, timeout=timeout
        )
        ctx.meta["graphql_client"] = client
        ctx.obj = client
        return ctx.invoke(f, *args, **kwargs)

    graphql_params = list(wrapper.__click_params__)  # type: ignore[attr-defined]
    existing_params = list(getattr(f, "__click_params__", []))
    result = update_wrapper(wrapper, f)
    result.__click_params__ = existing_params + graphql_params  # type: ignore[attr-defined]
    return result
