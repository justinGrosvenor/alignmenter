# Contributing

Use Python 3.10–3.14 on macOS or Linux. From the repository root, create a
virtual environment and install the test and documentation tools.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e 'alignmenter[test,docs]'
pytest alignmenter/tests
ruff check alignmenter
mkdocs build --strict
```

## Code and examples

The package lives in `alignmenter/src/alignmenter/`. Keep sample configurations
and datasets in its `data/` directory. Use synthetic examples and keep local
reports, credentials and raw conversations out of version control.

Add behavior tests under `alignmenter/tests/`. Mock network calls at the
provider boundary. Run the [quickstart](getting-started/quickstart.md) from a
fresh directory to check that installed examples work outside the checkout.

## Website and documentation

Run `mkdocs serve` from the repository root to preview the guides. Update
`mkdocs.yml` when adding or removing pages. For the website, use Node.js 22
or later and run `npm ci`, `npm run lint` and `npm run build` in `marketing/`.

## Submitting changes

Use a short imperative commit summary. Describe the behavior change, link any
related [issues](https://github.com/justinGrosvenor/alignmenter/issues), and
include the checks you ran and any required migration steps.
