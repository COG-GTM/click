(architecture)=

# Architecture & Internals

```{currentmodule} click
```

This page is a map of how Click works on the inside. It is aimed at
contributors and at advanced users who want to subclass core objects or
understand *why* Click behaves the way it does. Nothing here is required to
*use* Click — start with the {doc}`quickstart` for that — but it explains how
the pieces in {mod}`click` fit together once you go beyond the decorators.

```{contents}
:depth: 2
:local: true
```

## Module layout

The library lives in `src/click/`. Public names are re-exported from
`click/__init__.py`, so user code only ever imports from the top-level
package. Internally the modules are layered: the lower a module is in this
list, the fewer Click dependencies it has.

| Module | Responsibility |
| --- | --- |
| `core.py` | The object model: {class}`Context`, {class}`Command`, {class}`Group`, {class}`Parameter`, {class}`Option`, {class}`Argument`. The execution lifecycle lives here. |
| `decorators.py` | The `@command`, `@group`, `@option`, `@argument`, and `@pass_*` decorators that build the object model declaratively. |
| `types.py` | {class}`ParamType` and the built-in conversions (`INT`, `Choice`, `File`, `Path`, `Tuple`, range types, …). |
| `parser.py` | The low-level, internal token parser (`_OptionParser`). Turns a raw `argv` list into option/argument values. |
| `termui.py` | Terminal interaction: {func}`prompt`, {func}`confirm`, {func}`style`, {func}`progressbar`, {func}`echo_via_pager`, {func}`edit`, {func}`getchar`. |
| `_termui_impl.py` | Platform-specific implementations behind `termui` (progress bar rendering, pager, editor launching). |
| `formatting.py` | {class}`HelpFormatter` and text wrapping used to render `--help` pages. |
| `shell_completion.py` | The completion engine and per-shell ({class}`BashComplete`, {class}`ZshComplete`, {class}`FishComplete`) integration. |
| `testing.py` | {class}`CliRunner` and {class}`Result` for isolated, in-process testing of commands. |
| `exceptions.py` | The exception hierarchy ({class}`ClickException`, {class}`UsageError`, `Abort`, `Exit`, …). |
| `utils.py` | {func}`echo`, {class}`LazyFile`, {func}`open_file`, {func}`get_app_dir`, stream helpers, and `argv`/program-name detection. |
| `globals.py` | The thread-local context stack ({func}`get_current_context`, `push_context`, `pop_context`). |
| `_compat.py`, `_winconsole.py`, `_textwrap.py`, `_utils.py` | Private compatibility shims (stream handling, Windows console, text wrapping). |

The leading underscore is meaningful: `parser.py`'s public names are
deprecated and `_termui_impl`, `_compat`, `_winconsole` are private. Treat
them as implementation details that can change between minor releases.

## The object model

A Click application is a tree of {class}`Command` objects. The two things a
command owns are a **callback** (the function to run) and a list of
**parameters**.

- {class}`Command` is a single leaf command. Its callback does the work.
- {class}`Group` is a {class}`Command` that also holds *subcommands*. It
  resolves the next token in `argv` to a child command and dispatches to it.
  Groups can therefore be nested arbitrarily deep.
- {class}`CommandCollection` is a {class}`Group` that merges the subcommands of
  several other groups into one namespace.
- {class}`Parameter` is the base for {class}`Option` (e.g. `--count`) and
  {class}`Argument` (positional). Every parameter has a {class}`ParamType`
  that converts the raw string into a Python value.

### How decorators build the tree

The decorators in `decorators.py` are a thin, declarative front-end over the
classes above. Because decorators apply bottom-up while the reader writes them
top-down, Click stashes parameters on the function until the command is
created:

```python
# @option / @argument call _param_memo, which does roughly:
def _param_memo(f, param):
    if isinstance(f, Command):
        f.params.append(param)
    else:
        f.__click_params__ = getattr(f, "__click_params__", [])
        f.__click_params__.append(param)
```

When `@command` finally runs, it pops `__click_params__`, **reverses** it (to
undo the bottom-up decorator order), and passes the list to the `Command`
constructor. This is why the order in which you stack `@option`/`@argument`
decorators matches the order they appear in the generated `--help`. `@command`
also derives the command name from the function name (lowercased, `_` → `-`,
with `_command`/`_cmd`/`_group`/`_grp` suffixes stripped) and uses the
function's docstring as help text.

## Execution lifecycle

Calling a command (e.g. `cli()` at the bottom of a script) runs
{meth}`Command.main`. That single entry point orchestrates the whole run:

```text
Command.main(args, prog_name, standalone_mode=True)
│
├─ resolve args (sys.argv[1:]) and prog_name (_detect_program_name)
├─ _main_shell_completion()      # if running under a completion request, emit and exit
│
├─ make_context(prog_name, args) ──► parse_args(ctx, args)
│     │                                 │
│     │                                 ├─ make_parser(ctx) → _OptionParser
│     │                                 ├─ parser.parse_args(args) → opts, leftover, order
│     │                                 └─ for each param (in processing order):
│     │                                        param.handle_parse_result(ctx, opts, args)
│     │                                          → process_value → ctx.params[name] = value
│     │
│     └─ returns a fully-populated Context
│
├─ invoke(ctx)                   # Command: call callback; Group: dispatch to subcommand
│     └─ ctx.invoke(self.callback, **ctx.params)
│
└─ standalone_mode handling
      • catch ClickException → print message, sys.exit(exit_code)
      • catch Abort / EOFError / KeyboardInterrupt → exit 1
      • catch Exit → sys.exit(code)
      • else ctx.exit()
```

A few details worth knowing:

- **Parse, then process.** {meth}`Command.parse_args` first tokenizes
  *all* of `argv` with the parser, then processes parameters. Conversion and
  callbacks happen *after* parsing, not during it. See
  {ref}`callback-evaluation-order` for the consequences.
- **Standalone mode** is what makes a Click command behave like a "real"
  program: it converts exceptions to friendly messages and calls
  `sys.exit`. Passing `standalone_mode=False` (which {class}`CliRunner` and
  {meth}`Context.invoke` rely on) makes `main` *return* the callback's value
  and *re-raise* exceptions instead, so Click can be embedded.
- **Help, version, and completion** are implemented as ordinary *eager*
  options whose callbacks call `ctx.exit()`. They are not special-cased in the
  parser; they just run first (see below).

### Groups and dispatch

For a {class}`Group`, `invoke` does not just call a callback — it pulls the
next token out of the leftover args, calls {meth}`Group.resolve_command` to
look up the child {class}`Command`, builds a *child* {class}`Context` with the
group's context as `parent`, and recurses into the child's `invoke`. Two modes
exist:

- **Normal**: exactly one subcommand runs. The group's own callback runs first,
  then the resolved subcommand.
- **Chained** (`chain=True`): several subcommands run left-to-right, each with
  its own context, and their results are collected into a list. An optional
  *result callback* (`@group.result_callback()`) receives that list.

Subcommand lookup is pluggable: override {meth}`Group.get_command` /
{meth}`Group.list_commands` to load commands lazily, from plugins, etc.

## The parameter processing pipeline

This is the part of Click most people eventually need to understand. Each
{class}`Parameter` runs through {meth}`Parameter.handle_parse_result`, which
gathers the raw value from the highest-priority source, then
{meth}`Parameter.process_value` finalizes it.

**Value source precedence** (first match wins):

1. The command line (parsed `opts`).
2. The environment variable(s) named by `envvar`
   ({meth}`Parameter.resolve_envvar_value`).
3. The default value (`default`, which may be a callable).

The {class}`~click.core.ParameterSource` enum records which one was used, and
you can query it later with {meth}`Context.get_parameter_source`.

**`process_value`** then runs three steps:

1. **Type cast** via `type_cast_value` → {meth}`ParamType.convert`. For
   `nargs != 1`, `multiple`, or {class}`Tuple` types this recurses over the
   individual items.
2. **Required check** — if the value is still missing and the parameter is
   `required`, raise {class}`MissingParameter`.
3. **Callback** — if a per-parameter `callback` was supplied, call it with
   `(ctx, param, value)` and use its return value.

The fully-processed value is stored under the parameter's `name` in
`ctx.params`, which is what gets splatted into the command callback as keyword
arguments.

### The `UNSET` sentinel

A "not provided" value is represented internally by an `UNSET` sentinel rather
than `None`, so Click can distinguish "the user passed `None`" from "the user
passed nothing." `UNSET` is shielded from {meth}`ParamType.convert` and is
converted back to `None` before it ever reaches user code (both in the
callback path and in a final sweep at the end of `parse_args`). You generally
won't see it unless you are working inside `core.py`.

### Processing order and eagerness

The order in which parameters are processed is decided by
`iter_params_for_processing`, *not* by declaration order. The rules:

- **Eager parameters first.** Options marked `is_eager=True` (like `--help`
  and `--version`) are processed before everything else, so they can short-
  circuit the run by calling `ctx.exit()`.
- Within each eagerness tier, parameters are ordered by *when the user
  supplied them on the command line*, falling back to declaration order.

See {ref}`callback-evaluation-order` for a fuller treatment with examples.

## The Context

A {class}`Context` is the per-command-invocation state object. There is one
context per level of the command tree, linked to its `parent`, forming a
chain back to the root. It holds:

- `params` — the processed parameter values for this command.
- `obj` / `meta` — user state. `obj` is the conventional place to stash an
  application object; `@pass_obj`, `@pass_context`, and `make_pass_decorator`
  read from these. `meta` is a process-global dict for cross-cutting plugins.
- Resource management — {meth}`Context.call_on_close` and
  {meth}`Context.with_resource` register cleanup that runs when the context
  exits. {class}`LazyFile` handles opened via {class}`File` are closed this
  way.
- Behavior flags propagated to children: `resilient_parsing`,
  `allow_extra_args`, `token_normalize_func`, `help_option_names`, etc.

### The context stack

Contexts are also pushed onto a thread-local stack in `globals.py` while they
are active. {func}`get_current_context` reads the top of that stack, which is
how {func}`echo` colour defaults, {func}`prompt`, and the `@pass_context`
decorator find "the current context" without it being passed explicitly.
Entering a context (`with ctx:`) pushes it; exiting pops it and runs cleanup.

## The parsing layer

`parser.py` contains `_OptionParser`, a small hand-written parser loosely
descended from the stdlib `optparse`. It is deliberately *low-level and
internal*: it only knows about `_Option` and `_Argument` token specs, not
about Click's types, defaults, or callbacks. Its job is purely to turn
`["--count", "3", "name"]` into `({"count": "3"}, ["name"], order)`.

{meth}`Command.make_parser` builds an `_OptionParser` from the command's
parameters by calling each parameter's `add_to_parser`. Everything
higher-level — type conversion, env vars, prompting, required checks — happens
afterwards in the processing pipeline described above. Keeping the parser
dumb is what lets the rich behavior live on the `Parameter`/`ParamType`
objects instead. The module-level public names in `parser.py` are deprecated;
new code should not import them.

## Types

{class}`ParamType` is the conversion layer. The contract is small: implement
{meth}`~ParamType.convert(value, param, ctx) <ParamType.convert>` to return the
converted value or call `self.fail(...)` to raise a {class}`BadParameter`. The
built-ins in `types.py` cover numbers (with `IntRange`/`FloatRange` clamping),
`Choice`, `DateTime`, `File` (which integrates with the context's resource
cleanup), `Path`, `UUID`, and `Tuple` (a {class}`CompositeParamType` for
fixed-length heterogeneous values).

`convert_type` maps plain Python objects to a `ParamType`: a parameter's
`type` is inferred from its `default` when not given explicitly (e.g. a default
of `1` yields `INT`). This is why most options "just work" without specifying a
type.

## Help formatting

`--help` output is produced by {meth}`Command.format_help`, which writes into a
{class}`HelpFormatter`. The formatter offers section/indentation context
managers and `write_dl` (definition lists) for aligned two-column layouts, and
delegates wrapping to `wrap_text`/`_textwrap`. Commands assemble help from
several overridable hooks — `format_usage`, `format_help_text`,
`format_options`, and (for groups) `format_commands` — so subclasses can
customise individual sections without reimplementing the whole page.

## Shell completion

Completion is request-driven. A shell's completion script invokes your program
with a special env var set (`_<PROG>_COMPLETE`). {meth}`Command.main` detects
this in `_main_shell_completion` *before* normal execution and hands off to
`shell_completion.py`.

The engine re-parses the current (possibly incomplete) command line in
**resilient parsing** mode — errors are suppressed so a half-typed line still
produces a context — then walks to the deepest resolved command and asks it for
completions via `shell_complete`, which produces {class}`CompletionItem`
objects. The per-shell classes ({class}`BashComplete`, {class}`ZshComplete`,
{class}`FishComplete`, and any registered with `add_completion_class`) handle
emitting the source script and formatting results for that shell. See
{doc}`shell-completion` for usage.

## Testing

`testing.py` provides {class}`CliRunner`, the supported way to exercise
commands in-process. {meth}`CliRunner.invoke` runs a command with
`standalone_mode=False`, redirects `stdin`/`stdout`/`stderr` to in-memory
streams, optionally isolates the filesystem, and returns a {class}`Result`
capturing `output`, `exit_code`, and any `exception` (with traceback). Because
it reuses the same `main`/`invoke` path as production, tests observe real
parsing, conversion, and error handling. See {doc}`testing` for examples.

## Putting it together

When you run `myapp sub --count 3 file.txt`:

1. `myapp()` → {meth}`Command.main` resolves `argv` and checks for a
   completion request.
2. `make_context` → `parse_args`: the parser tokenizes the line; because
   `myapp` is a {class}`Group`, the leftover (`sub --count 3 file.txt`) is held
   for dispatch.
3. The group's `invoke` calls `resolve_command("sub")`, builds a child context
   with `myapp`'s context as parent, and recurses.
4. The child `parse_args` processes `--count` (source: command line → `INT`
   conversion → `3`) and the `file.txt` argument, storing them in
   `ctx.params`.
5. The child `invoke` calls the subcommand callback with `count=3,
   filename="file.txt"`.
6. Exceptions and exit codes bubble back up through standalone-mode handling in
   the root `main`.

From here, the {doc}`api` reference documents every class and method mentioned
above, and {doc}`click-concepts` digs deeper into specific behaviors such as
callback evaluation order.
