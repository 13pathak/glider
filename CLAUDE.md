# Glider

A voice and screen assistant for Windows. A Python brain (`src/glider`) plans; Rust clients (`clients/`) capture the screen, read controls and act. They speak one protocol, written in `protocol/`.

Read before you change things:

- `docs/PRODUCT.md`: how Glider should feel to use
- `CONTRIBUTING.md`: the rules for code, and what `make ci` checks
- `SECURITY.md`: what the safety gate promises
- `clients/MONOREPO.md`: layout, and how to build each part

## Commands

Linux, macOS and cloud sessions:

```bash
make venv && make test     # brain tests
make test-clients          # Rust clients against the real brain
make ci                    # everything GitHub checks
```

Windows has no `make`:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider
cargo test --manifest-path clients/Cargo.toml
```

Clone to a short path such as `C:\ft\glider`. Long paths break the Rust linker.

## Rules that are easy to break

- Tests never touch the real screen, mouse, keyboard or network. Use the fakes.
- Change `protocol/glider-protocol.v1.json` first, then the brain, then the clients.
- No home-folder paths and no personal emails in any tracked file. The leak scan fails the build.
- Don't commit handoff or session notes. This repository is public.
- `main`'s history was restarted on 23 December 2026. Clone again if your copy is older, and never merge with `--allow-unrelated-histories`.
- An installer the owner asks for is built from the latest commit on `main`.

## Working for the owner

These apply when you work for the owner (GitHub `13pathak`). Anyone else: use a branch and open a pull request.

- When work is done and tests pass, commit and push to `main` without asking.
- If the next step is obvious and reversible, do it. Ask only before deleting, publishing, spending money, or a real design choice.
- Commits never credit Claude. No `Co-Authored-By: Claude`, "Generated with" or session-link lines. If `git config user.name` says `Claude`, as in cloud sessions, run this before the first commit:

  ```bash
  git config user.name "Ram Krishan Pathak"
  git config user.email "229026118+13pathak@users.noreply.github.com"
  ```
