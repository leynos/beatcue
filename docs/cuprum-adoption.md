# Cuprum command runner adoption

## Provenance

- **Upstream:** <https://github.com/leynos/cuprum>
- **Release tag:** `v0.2.0-beta3`
- **Tag commit:** `2d1b6e25303c8357caf5e7d1d271c7e9641fbcc1`
- **PyPI distribution:** `cuprum==0.2.0b3`, uploaded 2026-12-13.
  - sdist: `cuprum-0.2.0b3.tar.gz`,
    `sha256:6fd58a9d70ec2c946d10a402fa9ff525056e503a908dbcb7cb4e2ec9cae28241`
  - `py3-none-any` wheel: `cuprum-0.2.0b3-py3-none-any.whl`,
    `sha256:a0381eafe0a9708cff0fda26df55e0960d192320d64fc73fd10c2984b9b6ea79`
- **Tag resolution:** `git ls-remote` on `refs/tags/v0.2.0-beta3` resolved to
  the commit above. The published sdist `cuprum/` package tree and its
  `pyproject.toml.orig` are identical to the tagged checkout; the checkout
  alone carries the `unittests/` tree and two Rust formatting configuration
  files, which the sdist build does not ship.

## Vendored guides

Both guides are imported verbatim from the tag commit by
`scripts/vendor_tagged_guides_cli.py` (tool version `0.0.0`) from
[agent-helper-scripts](https://github.com/leynos/agent-helper-scripts) at commit
`826ba3803b1d750d5c26d410ed254996fb9d9f16`.

| Upstream source                  | Local file                              |
| -------------------------------- | --------------------------------------- |
| `docs/users-guide.md`            | `docs/cuprum-users-guide.md`            |
| `docs/v0-2-0-migration-guide.md` | `docs/cuprum-v0-2-0-migration-guide.md` |

Invocation, run from the repository root with the upstream checkout at the
verified tag commit:

```sh
uv run --script <agent-helper-scripts>/scripts/vendor_tagged_guides_cli.py \
    --tag v0.2.0-beta3 \
    --repository leynos/cuprum \
    --source <cuprum-checkout>/docs \
    --output docs \
    --map users-guide.md=cuprum-users-guide.md \
    --map v0-2-0-migration-guide.md=cuprum-v0-2-0-migration-guide.md
```

The generator inserts the provenance note, converts upstream-relative links to
absolute revision-pinned URLs, turns links between the two vendored guides into
local links, and preserves code fences, inline code, footnotes and HTML
comments. Re-run the same command against a newer tag to refresh; do not edit
the generated files by hand.

Reproducibility was verified by running the same command a second time into a
scratch directory and diffing the result: both files are byte-for-byte
identical to the committed copies.

## Where this document sits in the documentation set

Repository-owned guidance about how BeatCue *uses* Cuprum lives in
[scripting standards](scripting-standards.md) and the
[developers' guide](developers-guide.md). The two `cuprum-*.md` files here are
imported upstream text and are indexed from `docs/contents.md`.
