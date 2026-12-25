<img src="logo.svg" alt="" width="72">

# Driftwatch

**Know which API change breaks your clients before they do.**

Driftwatch compares two OpenAPI 3.0 or 3.1 documents and sorts every change into breaking, risky or safe. It knows who sends the data: a new required field breaks clients when they send it, and is harmless when they receive it. It can also check recorded responses against the document.

![HTML report listing six breaking changes](docs/report.png)

## Install

You need Python 3.13 and Node with npm (built with Node 26). Node is only used to build the HTML report page. The package is not on PyPI.

```sh
cd ui
npm ci
npm run build
cd ..
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"
```

On Linux and macOS the folder is `.venv/bin` instead of `.venv/Scripts`. Driftwatch has only been run on Windows so far.

To build a wheel and use it elsewhere:

```sh
.venv/Scripts/python -m build --wheel
python -m pip install dist/driftwatch-0.1.0-py3-none-any.whl
```

## Compare two documents

```sh
cd examples
driftwatch diff bookings-v1.yaml bookings-v2.yaml
```

Part of the real output:

```text
BREAKING  property "length" became optional  response-property-became-optional
          at   GET /berths > response 200 application/json > [].length
          at   POST /bookings > response 201 application/json > berth.length
          at   GET /bookings/{bookingId} > response 200 application/json > berth.length
          old  bookings-v1.yaml:61 #/components/schemas/Berth/required/1
          new  bookings-v2.yaml:63 #/components/schemas/Berth/required
          why  Clients that rely on the field can receive an object without it.
```

A change in a shared component is one finding with every place it reaches, not one finding per operation.

| Option | Effect |
| --- | --- |
| `--format terminal\|json\|markdown\|html` | Output format. Without it, the ending of the `-o` file decides |
| `-o FILE` | Write to a file. HTML reports are one file that makes no network requests |
| `--fail-on breaking\|risky\|never` | What makes the command fail (default `breaking`) |
| `--show-safe` | List safe changes in the terminal |
| `--config FILE` | Ignore rules (default `.driftwatch.yml` if it exists) |
| `--as-of DATE` | Judge expiry dates as of another day |

| Exit code | Meaning |
| --- | --- |
| 0 | Passed |
| 1 | The check failed |
| 2 | Bad input or usage, including documents that are too complex |

To compare with the main branch in CI, pipe the old version in:

```sh
git show origin/main:openapi.yaml | driftwatch diff - openapi.yaml
```

`driftwatch rules` lists all 104 rules with their severity and reason.

## Ignore a change for a while

Every ignore needs a reason and an expiry date. It applies up to and including that day, then the finding counts again and the report says the rule expired.

```yaml
ignores:
  - rule: operation-removed
    operation: DELETE /bookings/*
    reason: no client has cancelled through the API since March
    expires: 2027-03-31
```

`rule`, `operation` and `path` accept `*`. An ignore for one operation leaves the other uses of a shared component in the report.

## Check recorded responses

```sh
driftwatch check bookings-v1.yaml responses.json
```

```text
INVALID  GET /bookings/{id} 200 (response 1)
         /berth/length: expected number, found string "12.5"  schema-mismatch
         rule #/components/schemas/Berth/properties/length/type
         /status: "cancelled" is not one of ["pending", "confirmed"]  schema-mismatch
         rule #/components/schemas/Booking/properties/status/enum

FAILED: 2 valid, 1 invalid, 0 unmatched
```

The recording is a HAR file or a small JSON file like [examples/responses.json](examples/responses.json). Calls that the document does not cover fail the check unless you pass `--allow-unmatched`. Output is terminal, JSON or Markdown.

## Untrusted documents

- References to files or URLs are refused. Only references inside the document are followed.
- YAML is read as plain data. Custom tags, duplicate keys and self-containing aliases are errors.
- File size, nesting, alias expansion, reference chains, comparison work and regular expression time all have limits. Passing one ends the run with exit code 2.
- Document text is escaped in every output format, and the HTML report carries a content security policy.

## Speed

Measured on a shared 24-core Windows 11 machine with Python 3.13, three runs each, whole command with JSON output. Driftwatch uses one core.

| Public documents | Size | Time |
| --- | --- | --- |
| GitHub REST, v2.1.0 against main | 11 MB and 15 MB | 3.4 to 3.6 s |
| Stripe, v1000 against master | 6 MB and 8 MB | 4.3 to 4.6 s |

The slowest hostile document in the tests is refused after about 27 s.

## Tests

```sh
.venv/Scripts/python -m pytest
.venv/Scripts/python -m mypy
.venv/Scripts/python -m ruff check .
cd ui
npm test
```

Property tests generate schemas and values. One checks that a change called safe still accepts every generated value that used to be valid. Another compares the validator with the `jsonschema` package.

The browser test drives the HTML report in Microsoft Edge. Point `PYTHON` at the interpreter that has Driftwatch installed and run `npm run test:browser` in `ui`.

## Limits

- Swagger 2.0, OpenAPI 3.2, `$dynamicRef` and documents split over several files are not supported.
- `not`, `if`, `contains` and similar keywords are compared as text and reported as risky. Changes behind a `$ref` inside them are not followed.
- Overlapping `oneOf` alternatives are detected for plain values and arrays, not for objects.
- Schemas that no operation uses are not compared. Neither are `encoding`, `links` and webhook parameters.
- `check` looks at responses only, not requests, and does not evaluate `unevaluatedItems`. Bodies that are not JSON are only checked for their media type.
- In 3.0 documents, `nullable: true` beside `allOf` counts as allowing null, which is what most authors mean.
