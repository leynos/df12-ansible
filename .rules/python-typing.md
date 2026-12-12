# Advanced Typing and Language Features (Python 3.12)

> This section documents the typing features available on this project's
> Python 3.12 baseline, chosen so that everything here runs on the Rocky
> Linux 10 system interpreter without `typing_extensions`. Use these features
> to write expressive, modern Python.
>
> Where a newer feature would be the natural choice, the section names the
> version that introduced it and gives the 3.12-compatible alternative to use
> instead.

## `enum.Enum`, `enum.IntEnum`, `enum.StrEnum`

Use `Enum` for fixed sets of related constants. Use `enum.auto()` to avoid
repeating values manually. Use `IntEnum` or `StrEnum` when interoperability
with integers or strings is required (e.g. for database or JSON serialization).

```python
import enum


class Status(enum.Enum):
    PENDING = enum.auto()
    COMPLETE = enum.auto()


class ErrorCode(enum.IntEnum):
    OK = 0
    NOT_FOUND = 404


class Role(enum.StrEnum):
    ADMIN = enum.auto()
    GUEST = enum.auto()
```

Use `auto()` when exact values are unimportant and you want to avoid
duplication. Avoid `auto()` in `IntEnum` where numeric meaning matters.

## `match` / `case` (Structural Pattern Matching)

Use structural pattern matching for branching over structured data. This is
especially useful for enums, discriminated unions, or pattern-rich data
structures.

```python
def handle_status(status: Status) -> str:
    match status:
        case Status.PENDING:
            return "Still processing"
        case Status.COMPLETE:
            return "Done"
```

## Generic Class Declarations (PEP 695)

Use bracketed class-level type variables directly for generic class
declarations.

```python
class Box[T]:
    def __init__(self, value: T):
        self.value = value
```

This is cleaner and avoids the indirection of separate `TypeVar` declarations.

## `Self` Type (PEP 673)

Use `Self` in fluent interfaces and builder-style APIs to indicate the method
returns the same instance.

```python
import typing as typ


class Builder:
    def add(self, value: int) -> typ.Self:
        self.values.append(value)
        return self
```

This improves tool support and enforces correct chaining semantics.

## `@override` Decorator (PEP 698)

Use `@override` to indicate that a method overrides one from a superclass. This
enables static analysis tools to detect typos and signature mismatches.

```python
import typing as typ


class Base:
    def run(self) -> None: ...


class Child(Base):
    @typ.override
    def run(self) -> None:
        print("Running")
```

This decorator is a no-op at runtime but improves tooling correctness.

## `TypeGuard` (PEP 647)

Use `TypeGuard[T]` to define custom runtime type guards that narrow types in
type checkers.

```python
import typing as typ


def is_str_list(val: list[object]) -> typ.TypeGuard[list[str]]:
    return all(isinstance(x, str) for x in val)
```

Unlike a bare `bool` return, this informs the type checker that `val` is now
`list[str]` in the positive branch.

`typing.TypeIs` (PEP 742), which also narrows the negative branch and is the
better default, only landed in Python 3.13. It is unavailable on the 3.12
baseline and this project does not depend on `typing_extensions`, so use
`TypeGuard` and place any needed negative-branch narrowing behind an explicit
`isinstance` check.

## Defaults for TypeVars (PEP 696) — not available on 3.12

TypeVar defaults (`T = TypeVar("T", default=int)`, and the `class Box[T = int]`
syntax) arrived in Python 3.13. They are unavailable on the 3.12 baseline.

Give the generic parameter explicitly at each use site instead, and supply a
concrete alias for the common case:

```python
class Box[T]:
    def __init__(self, value: T) -> None:
        self.value = value


type IntBox = Box[int]
```

This keeps call sites unambiguous without reaching for `typing_extensions`.

## Standard Library Generics (PEP 585)

Use built-in generics from the standard library (`list`, `dict`, `tuple`, etc.)
instead of `typing.List`, `typing.Dict`, etc.

```python
names: list[str] = ["Alice", "Bob"]
```

This reduces imports and reflects the modern style.

## Union Syntax and Optional (PEP 604)

Use `|` to write union types, and `A | None` instead of `Optional[A]`.

```python
value: int | None = None
```

This is more concise and readable, especially for nested types.

## Type Aliases using `type`

Use the `type` keyword to create type aliases with better IDE and runtime
support.

```python
type StrDict = dict[str, str]
```

This replaces `StrDict = TypeAlias = ...` and is preferred in modern Python.

The `type` statement is a 3.12 feature, so it is available across this
project's supported interpreters; prefer it over `typing.TypeAlias`. Code that
must also run on Python 3.11 or earlier — for example, anything vendored from
upstream — keeps the older `typing.TypeAlias` syntax with `# noqa: UP040` so
`ruff` does not flag it.

Place alias definitions after the import block, and group aliases shared across
a package in a single `types` module to avoid duplication.

## `from __future__ import annotations`

Without `from __future__ import annotations`, Python 3.12 eagerly evaluates
module-level variable, class-body attribute, and function parameter/return
annotations at definition time; local variable annotations inside a function
body are not evaluated — the compiler elides them, and they never appear in
`__annotations__`. Deferred evaluation under PEP 649 only became the default in
Python 3.14. On this baseline, the import is therefore still load-bearing: it
is what makes `if typ.TYPE_CHECKING` imports and forward references work
without quoting.

```python
from __future__ import annotations
```

Add it to any module that annotates with a name which is not available at
runtime. In practice that means any module whose imports Ruff's `TC` rules have
moved into an `if typ.TYPE_CHECKING` block, plus any module using forward
references to classes defined later in the file. The alternative — quoting each
such annotation — is noisier, so prefer the future import.

Note that `FA` is selected in `pyproject.toml` but rarely fires at
`target-version = "py312"` because PEP 585 and PEP 604 syntax is native on
3.12. Treat the rule as a backstop, not as the thing that tells you the import
is needed.

The import does change runtime behaviour for code that reads annotations back —
pydantic-style validation, dataclass field introspection, and pytest-bdd step
discovery. Those consumers receive strings and must resolve them, so every type
they touch has to be importable at runtime rather than hidden behind a
`TYPE_CHECKING` block. Where a module is consumed that way, either keep those
specific imports unconditional or omit the future import for that module.

## `if typ.TYPE_CHECKING`

Use this conditional to guard imports required only for static typing.

```python
import typing as typ

if typ.TYPE_CHECKING:
    from mypackage.internal import InternalType
```

This avoids runtime import costs or circular imports.

## Standard Aliases

Use the following import aliases consistently:

```python
import collections.abc as cabc
import datetime as dt
import msgspec.json as msjson
import typing as typ
import unittest.mock as mock
```

This simplifies common types such as `dt.datetime`, `cabc.Iterable`,
`cabc.Callable`, and `typ.Self`, and helps disambiguate usage.

These aliases are enforced, not merely suggested. `pyproject.toml` sets
`flake8-import-conventions`, which bans `from typing import ...`,
`from datetime import ...`, `from collections.abc import ...`,
`from dataclasses import ...`, `from enum import ...`,
`from unittest.mock import ...`, and `from msgspec import ...`. A separate
alias table then pins five of those modules — `collections.abc`, `datetime`,
`unittest.mock`, `msgspec.json`, and `typing` — to the names shown above.
`dataclasses` and `enum` are banned only as `from`-imports; they carry no
configured alias, so import them plain: `import dataclasses` and `import enum`.
A bare `import typing` raises ICN001.

This applies to test modules too. The per-file `ICN003` exemption that once let
tests use unqualified `from` imports was removed in #149, so the aliases now
hold across the whole tree with no carve-out.

`flake8-tidy-imports.banned-api` additionally rejects the deprecated `typing`
generics (`typ.List`, `typ.Dict`, `typ.Callable`, `typ.Iterable`, and the rest)
in favour of the builtin or `cabc` equivalent, which is the PEP 585 guidance
above stated as a lint rule.

______________________________________________________________________

These conventions promote clarity and tool compatibility within the Python 3.12
baseline that the Rocky Linux 10 system interpreter provides.
