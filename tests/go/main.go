//go:build countdownapi_check

// What tests/contract_helpers.py builds against go/countdownapi and runs for each value a test checks against a
// schema: it reads the value (stdin) into the Go type of the schema its argument names, refusing a field the type
// doesn't have, and prints what the type writes back, which the test then checks against the schema.
//
// contract_helpers.py builds it in a directory of its own, beside the schemas.go it writes (the `schemas` map, each
// type by its name in lower case, as a type spells an initialism in capitals: DeviceId's is DeviceID), with the build tag countdownapi_check: without it, this repository's Go module leaves it out.
package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"strings"
)

func main() {
	if len(os.Args) != 2 {
		fail("usage: check SCHEMA < value.json")
	}
	value, ok := schemas[strings.ToLower(os.Args[1])]
	if !ok {
		fail("go/countdownapi has no type " + os.Args[1])
	}
	in, err := io.ReadAll(os.Stdin)
	if err != nil {
		fail(err.Error())
	}
	target := value()
	decoder := json.NewDecoder(bytes.NewReader(in))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(target); err != nil {
		fail("reading it as " + os.Args[1] + ": " + err.Error())
	}
	out, err := json.Marshal(target)
	if err != nil {
		fail("writing it as " + os.Args[1] + ": " + err.Error())
	}
	fmt.Println(string(out))
}

func fail(message string) {
	fmt.Fprintln(os.Stderr, message)
	os.Exit(1)
}
