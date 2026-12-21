# Check receipts in CI

If you keep receipts, for an audit trail or as test fixtures, check them on every change. A
receipt that recomputes today recomputes forever, so a failure means a file was changed or an
implementation regressed.

## A check script

Keep each receipt as the folder `pricebook quote --save` writes, under `receipts/`. This script
checks every folder against the seller named in its receipt. `--historical` asks only whether
the receipt is the right price for its request, not whether the quote is still live.

```sh file=check-receipts.sh
#!/bin/sh
# Check every saved quote under receipts/. Exit 1 if any fails.
status=0
for folder in receipts/*/; do
  origin=$(sed -n 's/.*"seller_origin":"\([^"]*\)".*/\1/p' "$folder/receipt.json")
  pricebook check "$folder" --origin "$origin" --historical > /dev/null 2>&1
  case $? in
    0) echo "holds       $folder" ;;
    3) echo "incomplete  $folder (something is listed under outstanding)" ;;
    *) echo "FAILED      $folder"; status=1 ;;
  esac
done
exit $status
```

Try it with two saved quotes from the sample seller:

```sh
pricebook quote https://pricebook.stellarminds.ai api.call=2500 --save receipts/calls
pricebook quote https://pricebook.stellarminds.ai support.priority=1 --save receipts/support
sh check-receipts.sh
```

```output
holds       receipts/calls/
holds       receipts/support/
```

Change a receipt and the script fails:

```sh
sed -i.bak 's/"total":"1250"/"total":"1150"/' receipts/calls/receipt.json
```

```console
$ sh check-receipts.sh
FAILED      receipts/calls/
holds       receipts/support/
```

## In GitHub Actions

```yaml
name: receipts
on: [push, pull_request]
permissions:
  contents: read
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install "git+https://github.com/Sharathvc23/pricebook.md#subdirectory=python"
      - run: sh check-receipts.sh
```

The check needs no network: each folder holds the key set the quote was checked with.

## Next

- [Check a receipt someone hands you](check.md)
- [What a receipt proves](receipts.md)
