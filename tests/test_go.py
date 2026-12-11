"""The Go package in go/countdownapi: a type per schema, which reads each example and writes back what it allows.

contract_helpers.check runs every value the other tests check against a schema through its Go type too; these say
when it can't (no Go), and check what that relies on.
"""

import json
import shutil
import subprocess

import pytest
from contract_helpers import ROOT, check_go, contract, go_checker

from countdown_api import fixtures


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
