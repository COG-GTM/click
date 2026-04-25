from __future__ import annotations

import click


@click.command()
def hello() -> None:
    """A simple CLI that says hello."""
    click.echo("hello mate")


if __name__ == "__main__":
    hello()
