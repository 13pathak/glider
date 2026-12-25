---
name: verify
description: Prove a Glider change works. Runs the tests for the part that changed, compares any failure with main, and for voice, clicking or speed says what has to be tried on a real PC. Use before every commit that touches code.
---

# Verify Glider

## 1. Test the part you changed

| Changed | Run |
|---|---|
| `src/glider/` | the matching `tests/test_*.py` files first, then all of `pytest` |
| `clients/` | `cargo test --manifest-path clients/Cargo.toml`, plus `make check-windows` where `make` exists |
| `protocol/` | `make test-protocol`, then both of the above |
| packaging | the `tests/test_msi_*.py` files |

The full Python suite takes several minutes. Run it in the background, or in parallel with `pytest-xdist` (`-n 4`).

Then the two quick scans:

```bash
python scripts/ci/gate.py leaks
python scripts/ci/gate.py conflicts
```

## 2. Compare failures with main

Some tests may already be failing on `main`. Check before you blame your change or dismiss it:

```bash
gh run list --workflow CI --branch main --limit 3
gh run view <id> --log-failed | grep "FAILED tests"
```

- Fails on `main` too: say so and name the test. If it is quick to fix, fix it in its own commit.
- Fails only with your change: it is yours. Fix it before you commit.

Never call the build green when it isn't.

## 3. Bug fixes and speed

- Bug: add a test that fails without the fix. Copy the real wording or page layout from the log that showed it.
- Speed: run `make bench-speed` before and after, and report both numbers. Faster by feel doesn't count.

## 4. What tests can't show

Voice, clicks on real pages and the pointer need a real Windows PC. If you can't try it there, give the user a list of at most three things to say or do, and what should happen for each.

## 5. After pushing

Read the CI result for your commit. New failures compared with step 2 are yours.

## Report

What you ran, what passed, what was already failing on `main`, and what still needs a real PC.
