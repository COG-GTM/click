import json
import urllib.error
import urllib.request

import click

BASE_URL = "https://pokeapi.co/api/v2"


def api_request(endpoint):
    """Make a GET request to the PokeAPI and return parsed JSON."""
    url = f"{BASE_URL}/{endpoint}"
    req = urllib.request.Request(url, headers={"User-Agent": "pokemon-cli/1.0"})
    try:
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise click.ClickException(f"Not found: {endpoint}")
        raise click.ClickException(f"API error ({e.code}): {e.reason}")
    except urllib.error.URLError as e:
        raise click.ClickException(f"Connection error: {e.reason}")


def format_id(id_num):
    """Format a Pokemon ID as a padded string."""
    return f"#{id_num:04d}"


def stat_bar(value, max_value=255, width=20):
    """Render a simple bar for stat display."""
    filled = int(value / max_value * width)
    return f"{'█' * filled}{'░' * (width - filled)}"


@click.group()
@click.version_option("1.0.0")
def cli():
    """A CLI for exploring the Pokemon API.

    Look up Pokemon, abilities, moves, and type matchups using data
    from PokeAPI (https://pokeapi.co).
    """


@cli.command()
@click.argument("name_or_id")
def pokemon(name_or_id):
    """Look up a Pokemon by name or ID.

    Shows basic info including types, abilities, stats, and physical
    characteristics.

    \b
    Examples:
        pokemon pokemon pikachu
        pokemon pokemon 25
    """
    data = api_request(f"pokemon/{name_or_id.lower()}")

    name = data["name"].capitalize()
    pid = format_id(data["id"])
    types = ", ".join(t["type"]["name"].capitalize() for t in data["types"])
    abilities = ", ".join(
        a["ability"]["name"].replace("-", " ").title()
        + (" (hidden)" if a["is_hidden"] else "")
        for a in data["abilities"]
    )
    height = data["height"] / 10
    weight = data["weight"] / 10

    click.secho(f"\n  {pid}  {name}", fg="bright_yellow", bold=True)
    click.echo(f"  Type:      {types}")
    click.echo(f"  Height:    {height} m")
    click.echo(f"  Weight:    {weight} kg")
    click.echo(f"  Abilities: {abilities}")

    click.secho("\n  Base Stats:", bold=True)
    for s in data["stats"]:
        stat_name = s["stat"]["name"].replace("-", " ").title()
        value = s["base_stat"]
        bar = stat_bar(value)
        click.echo(f"    {stat_name:<20s} {value:>3d}  {bar}")
    click.echo()


@cli.command()
@click.argument("name_or_id")
def ability(name_or_id):
    """Look up an ability by name or ID.

    Shows the ability description and which Pokemon can have it.

    \b
    Examples:
        pokemon ability overgrow
        pokemon ability 65
    """
    data = api_request(f"ability/{name_or_id.lower()}")

    name = data["name"].replace("-", " ").title()
    effect_entries = [
        e for e in data["effect_entries"] if e["language"]["name"] == "en"
    ]
    effect = (
        effect_entries[0]["effect"] if effect_entries else "No description available."
    )

    short_entries = [e for e in data["effect_entries"] if e["language"]["name"] == "en"]
    short = short_entries[0].get("short_effect", "") if short_entries else ""

    click.secho(f"\n  {name}", fg="bright_cyan", bold=True)
    if short:
        click.echo(f"  {short}")
    click.echo()

    click.secho("  Full Description:", bold=True)
    for line in click.wrap_text(effect, width=70).split("\n"):
        click.echo(f"    {line}")

    poke_list = [p["pokemon"]["name"].capitalize() for p in data["pokemon"][:20]]
    if poke_list:
        click.secho(
            f"\n  Pokemon with this ability ({len(data['pokemon'])} total):", bold=True
        )
        click.echo(f"    {', '.join(poke_list)}")
        if len(data["pokemon"]) > 20:
            click.echo(f"    ... and {len(data['pokemon']) - 20} more")
    click.echo()


@cli.command()
@click.argument("name_or_id")
def move(name_or_id):
    """Look up a move by name or ID.

    Shows move stats including type, power, accuracy, and PP.

    \b
    Examples:
        pokemon move thunderbolt
        pokemon move 85
    """
    data = api_request(f"move/{name_or_id.lower()}")

    name = data["name"].replace("-", " ").title()
    move_type = data["type"]["name"].capitalize()
    category = (
        data["damage_class"]["name"].capitalize() if data["damage_class"] else "N/A"
    )
    power = data["power"] if data["power"] else "---"
    accuracy = f"{data['accuracy']}%" if data["accuracy"] else "---"
    pp = data["pp"] if data["pp"] else "---"

    effect_entries = [
        e for e in data["effect_entries"] if e["language"]["name"] == "en"
    ]
    effect = (
        effect_entries[0]["short_effect"]
        if effect_entries
        else "No description available."
    )
    effect = effect.replace("$effect_chance", str(data.get("effect_chance") or ""))

    click.secho(f"\n  {name}", fg="bright_green", bold=True)
    click.echo(f"  Type:     {move_type}")
    click.echo(f"  Class:    {category}")
    click.echo(f"  Power:    {power}")
    click.echo(f"  Accuracy: {accuracy}")
    click.echo(f"  PP:       {pp}")
    click.echo()
    click.secho("  Effect:", bold=True)
    for line in click.wrap_text(effect, width=70).split("\n"):
        click.echo(f"    {line}")
    click.echo()


@cli.command("type")
@click.argument("name")
def type_info(name):
    """Look up a type and its damage relations.

    Shows what types the given type is strong and weak against.

    \b
    Examples:
        pokemon type fire
        pokemon type electric
    """
    data = api_request(f"type/{name.lower()}")

    type_name = data["name"].capitalize()
    relations = data["damage_relations"]

    click.secho(f"\n  {type_name} Type", fg="bright_magenta", bold=True)

    sections = [
        ("double_damage_to", "Super effective against (2x)", "green"),
        ("half_damage_to", "Not very effective against (0.5x)", "yellow"),
        ("no_damage_to", "No effect against (0x)", "red"),
        ("double_damage_from", "Weak to (2x)", "red"),
        ("half_damage_from", "Resists (0.5x)", "green"),
        ("no_damage_from", "Immune to (0x)", "bright_green"),
    ]

    for key, label, color in sections:
        types = [t["name"].capitalize() for t in relations[key]]
        if types:
            click.echo()
            click.secho(f"  {label}:", fg=color, bold=True)
            click.echo(f"    {', '.join(types)}")
    click.echo()


@cli.command("types")
def list_types():
    """List all Pokemon types."""
    data = api_request("type?limit=50")

    click.secho("\n  Pokemon Types:", bold=True)
    for t in data["results"]:
        name = t["name"].capitalize()
        if name not in ("Shadow", "Unknown"):
            click.echo(f"    - {name}")
    click.echo()


@cli.command()
@click.option(
    "--limit", "-l", default=20, show_default=True, help="Number of results to show."
)
@click.option("--offset", "-o", default=0, show_default=True, help="Starting offset.")
def pokedex(limit, offset):
    """Browse the Pokedex.

    Lists Pokemon with pagination support.

    \b
    Examples:
        pokemon pokedex
        pokemon pokedex --limit 50
        pokemon pokedex -l 10 -o 100
    """
    data = api_request(f"pokemon?limit={limit}&offset={offset}")

    total = data["count"]
    click.secho(
        f"\n  Pokedex (showing {offset + 1}-{offset + len(data['results'])} of {total}):",
        bold=True,
    )
    for entry in data["results"]:
        url_parts = entry["url"].rstrip("/").split("/")
        pid = int(url_parts[-1])
        name = entry["name"].capitalize()
        click.echo(f"    {format_id(pid)}  {name}")
    click.echo()

    if data.get("next"):
        click.secho(
            f"  Use --offset {offset + limit} to see the next page.", fg="bright_black"
        )
        click.echo()


@cli.command("generations")
def list_generations():
    """List all Pokemon generations."""
    data = api_request("generation?limit=20")

    click.secho("\n  Pokemon Generations:", bold=True)
    for g in data["results"]:
        name = g["name"]
        num = name.split("-")[1].upper()
        click.echo(f"    Gen {num}  ({name})")
    click.echo()
    click.secho(
        "  Use 'pokemon generation <number>' to see Pokemon in a generation.",
        fg="bright_black",
    )
    click.echo()


@cli.command()
@click.argument("gen_number", type=int)
def generation(gen_number):
    """List all Pokemon in a generation.

    Shows the Pokemon introduced in the specified generation number.

    \b
    Examples:
        pokemon generation 1
        pokemon generation 6
    """
    data = api_request(f"generation/{gen_number}")

    parts = data["name"].split("-")
    gen_name = f"{parts[0].capitalize()} {parts[1].upper()}"
    region = data["main_region"]["name"].capitalize()
    species = sorted(
        data["pokemon_species"],
        key=lambda s: int(s["url"].rstrip("/").split("/")[-1]),
    )

    click.secho(f"\n  {gen_name}  —  {region} Region", fg="bright_yellow", bold=True)
    click.secho(f"  {len(species)} Pokemon introduced\n", fg="bright_black")

    for s in species:
        url_parts = s["url"].rstrip("/").split("/")
        pid = int(url_parts[-1])
        name = s["name"].capitalize()
        click.echo(f"    {format_id(pid)}  {name}")
    click.echo()


@cli.command()
@click.argument("name_or_id")
def nature(name_or_id):
    """Look up a nature by name or ID.

    Shows which stats are increased and decreased.

    \b
    Examples:
        pokemon nature adamant
        pokemon nature 2
    """
    data = api_request(f"nature/{name_or_id.lower()}")

    name = data["name"].capitalize()
    increased = data["increased_stat"]
    decreased = data["decreased_stat"]

    click.secho(f"\n  {name} Nature", fg="bright_yellow", bold=True)
    if increased and decreased:
        inc = increased["name"].replace("-", " ").title()
        dec = decreased["name"].replace("-", " ").title()
        click.secho(f"  +{inc}", fg="green")
        click.secho(f"  -{dec}", fg="red")
    else:
        click.echo("  Neutral (no stat changes)")
    click.echo()
