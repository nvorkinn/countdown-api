"""What the contract's tests share: store.yaml itself, and checking a value against one of its schemas.

`check(schema, value)` checks a JSON value every way a consumer might: against the schema itself with jsonschema
(which the tests skip without; this repository's CI has it), with the schema's Pydantic model in
countdown_api.models, as it would arrive from Redis (its JSON), and with the schema's Go type in go/countdownapi
(which it leaves out without Go; this repository's CI has it, and test_go.py says when it is skipped).
"""

import atexit
import json
import re
import shutil
import subprocess
import tempfile
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import TypeAdapter

from countdown_api import models

ROOT = Path(__file__).resolve().parents[1]


@cache
def contract() -> dict[str, Any]:
    """Return store.yaml, parsed."""
    return yaml.safe_load((ROOT / "store.yaml").read_text(encoding="utf-8"))


def check_schema(name: str, value: Any) -> None:  # noqa: ANN401 -- any JSON
    """Fail unless `value` is what the schema `name` allows, by jsonschema; skip without jsonschema."""
    jsonschema = pytest.importorskip("jsonschema")
    schema = {"$defs": contract()["$defs"], "$ref": f"#/$defs/{name}"}
    jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(value)


def check_schema_property(name: str, field: str, value: Any) -> None:  # noqa: ANN401 -- any JSON
    """Fail unless `value` is what the schema `name` allows for its property `field`; skip without jsonschema.

    For a hash's text fields beside one that isn't JSON (FrameRecord's frame).
    """
    jsonschema = pytest.importorskip("jsonschema")
    schema = {"$defs": contract()["$defs"], **contract()["$defs"][name]["properties"][field]}
    jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker()).validate(value)


def check_model(name: str, value: Any) -> Any:  # noqa: ANN401 -- any JSON, and whatever its model makes of it
    """Return `value` read with the schema `name`'s model, from its JSON, as a consumer reads it from Redis."""
    return TypeAdapter(getattr(models, name)).validate_json(json.dumps(value))


_GO_TYPE = re.compile(r"^type ([A-Z]\w*) ", re.MULTILINE)


def build_go(name: str, files: dict[str, str], *, tags: str = "") -> Path | None:
    """Build a Go program of `files` ({name: source}) against this repository's Go packages; None without Go.

    It is a module of its own, in a workspace with this repository's, so it imports go/countdownapi (and
    go/countdownapi/keys) as they are here, on the Go this repository's go.mod asks for.
    """
    go = shutil.which("go")
    if go is None:
        return None
    directory = Path(tempfile.mkdtemp(prefix=f"countdown-api-{name}-"))
    atexit.register(shutil.rmtree, directory, ignore_errors=True)
    version = re.search(r"^go (\S+)$", (ROOT / "go.mod").read_text("utf-8"), re.MULTILINE)
    go_line = f"go {version[1]}\n" if version else ""
    (directory / "go.mod").write_text(f"module {name}\n\n{go_line}")
    (directory / "go.work").write_text(f"{go_line}\nuse (\n\t.\n\t{ROOT}\n)\n")
    for file, source in files.items():
        (directory / file).write_text(source)
    program = directory / name
    subprocess.run([go, "build", "-tags", tags, "-o", str(program), "."], cwd=directory, check=True)  # noqa: S603
    return program


@cache
def go_checker() -> Path | None:
    """Build tests/go/main.go against go/countdownapi and return the program, or None without Go."""
    package = ROOT / "go" / "countdownapi"
    names = sorted({name for path in package.glob("*.go") for name in _GO_TYPE.findall(path.read_text("utf-8"))})
    # By name in lower case: a schema's Go type spells an initialism in capitals (DeviceId's is DeviceID).
    lowered = {name.lower(): name for name in names}
    assert len(lowered) == len(names), "two Go types whose names differ only in case"
    entries = "".join(f'\t"{key}": func() any {{ return new(api.{name}) }},\n' for key, name in lowered.items())
    schemas = (
        "//go:build countdownapi_check\n\npackage main\n\n"
        'import api "github.com/nvorkinn/countdown-api/go/countdownapi"\n\n'
        f"var schemas = map[string]func() any{{\n{entries}}}\n"
    )
    main = (ROOT / "tests" / "go" / "main.go").read_text("utf-8")
    return build_go("check", {"main.go": main, "schemas.go": schemas}, tags="countdownapi_check")


def check_go(name: str, value: Any) -> Any:  # noqa: ANN401 -- any JSON
    """Return `value` as the schema `name`'s Go type writes it back, having read it; None without Go.

    Fail if the type can't read it (a field it doesn't have, a value of another type) or writes back what the
    schema doesn't allow.
    """
    program = go_checker()
    if program is None:
        return None
    ran = subprocess.run([program, name], input=json.dumps(value), capture_output=True, text=True, check=False)  # noqa: S603
    if ran.returncode:
        pytest.fail(f"go/countdownapi: {ran.stderr.strip()}")
    written = json.loads(ran.stdout)
    check_schema(name, written)
    return written


def check(name: str, value: Any) -> Any:  # noqa: ANN401 -- any JSON
    """Fail unless `value` is what the schema `name` allows, every way; return what its model makes of it."""
    check_schema(name, value)
    check_go(name, value)
    return check_model(name, value)
