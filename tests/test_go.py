"""The Go packages: go/countdownapi's types, which read each example, and go/countdownapi/keys, keys.py's twin.

contract_helpers.check runs every value the other tests check against a schema through its Go type too, which has to
write back what the schema allows; these say when it can't (no Go), and check what that relies on. The keys package
has every key, constant, TTL and source keys.py has, with the same values.
"""

import json
import re
import shutil
import subprocess
from typing import Any

import pytest
from contract_helpers import ROOT, build_go, check_go, contract, go_checker

from countdown_api import fixtures, keys


@pytest.fixture(scope="module")
def go() -> str:
    """Return the go command, or skip: without it, contract_helpers.check leaves the Go types out."""
    found = shutil.which("go")
    if found is None:
        pytest.skip("no Go (go) to build go/countdownapi with")
    return found


def test_the_package_builds_and_vets(go: str) -> None:
    subprocess.run([go, "vet", "./..."], cwd=ROOT, check=True)  # noqa: S603


def test_every_schema_has_a_go_type(go: str) -> None:  # noqa: ARG001 -- needs Go
    program = go_checker()
    assert program is not None
    for name in contract()["$defs"]:
        ran = subprocess.run([program, name], input="null", capture_output=True, text=True, check=False)  # noqa: S603
        assert "has no type" not in ran.stderr, name


def test_an_example_is_written_back_as_it_was_read(go: str) -> None:  # noqa: ARG001 -- needs Go
    report = fixtures.load("frame_poll.json")["report"]
    assert check_go("FrameReport", report) == report


def test_a_field_the_schema_doesnt_have_is_refused(go: str) -> None:  # noqa: ARG001 -- needs Go
    program = go_checker()
    assert program is not None
    value = json.dumps({**fixtures.load("frame_poll.json")["report"], "extra": 1})
    ran = subprocess.run([program, "FrameReport"], input=value, capture_output=True, text=True, check=False)  # noqa: S603
    assert ran.returncode == 1
    assert 'unknown field "extra"' in ran.stderr


def test_vehicle_counts_write_every_kind_even_at_zero(go: str) -> None:  # noqa: ARG001 -- needs Go
    # An empty VehicleCounts{} in Go: every kind is always there to read, so each is written, as 0.
    program = go_checker()
    assert program is not None
    ran = subprocess.run([program, "VehicleCounts"], input="{}", capture_output=True, text=True, check=True)  # noqa: S603
    kinds = ("bike", "ebike", "scooter", "cargo_bike", "moped", "other")
    assert json.loads(ran.stdout) == dict.fromkeys(kinds, 0)


# The Go names of the contract's (snake_case) names, as consumers write them: `spotify_top` is SpotifyTop, a
# `device_id` parameter deviceID.
_INITIALISMS = {"id": "ID", "url": "URL"}


def _go_name(name: str) -> str:
    return "".join(_INITIALISMS.get(word, word.capitalize()) for word in re.split(r"[^0-9a-z]+", name) if word)


def test_go_keys_are_the_python_keys(go: str) -> None:  # noqa: ARG001 -- needs Go
    """Every builder (with the same arguments), constant, prefix, TTL and source in Go is what keys.py has."""
    expected: dict[str, Any] = {"prefix": keys.PREFIX, "sources": list(keys.SOURCES)}
    go_values = {"prefix": "keys.Prefix", "sources": "keys.Sources"}
    for name, key in contract()["keys"].items():
        constant = re.sub(r"\W", "_", name).upper()
        params = re.findall(r"\{(\w+)\}", key["pattern"])
        if params:
            # A space, lower case and a letter beyond ASCII, which a hash and a place's form both change.
            arguments = [f"{param} Å b{index}" for index, param in enumerate(params)]
            expected[f"key {name}"] = getattr(keys, name)(*arguments)
            go_values[f"key {name}"] = f"keys.{_go_name(name)}({', '.join(json.dumps(a) for a in arguments)})"
        else:
            expected[f"key {name}"] = getattr(keys, constant)
            go_values[f"key {name}"] = f"keys.{_go_name(name)}"
        if hasattr(keys, f"{constant}_PREFIX"):
            expected[f"prefix {name}"] = getattr(keys, f"{constant}_PREFIX")
            go_values[f"prefix {name}"] = f"keys.{_go_name(name)}Prefix"
        for unit, milliseconds in (("S", 1000), ("MS", 1)):
            if hasattr(keys, f"{constant}_TTL_{unit}"):
                expected[f"ttl {name}"] = getattr(keys, f"{constant}_TTL_{unit}") * milliseconds
                go_values[f"ttl {name}"] = f"keys.{_go_name(name)}TTL.Milliseconds()"
    entries = "".join(f"\t\t{json.dumps(label)}: {value},\n" for label, value in go_values.items())
    main = (
        "package main\n\n"
        'import (\n\t"encoding/json"\n\t"os"\n\n\t"github.com/nvorkinn/countdown-api/go/countdownapi/keys"\n)\n\n'
        f"func main() {{\n\tvalues := map[string]any{{\n{entries}\t}}\n"
        "\tif err := json.NewEncoder(os.Stdout).Encode(values); err != nil {\n\t\tpanic(err)\n\t}\n}\n"
    )
    program = build_go("keys", {"main.go": main})
    assert program is not None
    printed = subprocess.run([program], capture_output=True, text=True, check=True).stdout  # noqa: S603
    assert json.loads(printed) == expected


def test_a_go_key_is_the_one_its_example_names(go: str) -> None:  # noqa: ARG001 -- needs Go
    # device_bikes.json's first touchscreen's position, as v1:sub:bikes has it, is a key bikes.json stores.
    position = fixtures.load("device_bikes.json")["devices"][0]["bikes_config"]["position"]
    member = f"{position['latitude']:.4f},{position['longitude']:.4f}"
    main = (
        'package main\n\nimport (\n\t"fmt"\n\n\t"github.com/nvorkinn/countdown-api/go/countdownapi/keys"\n)\n\n'
        f"func main() {{\n\tfmt.Print(keys.Bikes({json.dumps(member)}))\n}}\n"
    )
    program = build_go("bikes", {"main.go": main})
    assert program is not None
    key = subprocess.run([program], capture_output=True, text=True, check=True).stdout  # noqa: S603
    assert key in {entry["key"] for entry in fixtures.load("bikes.json")["positions"]}
