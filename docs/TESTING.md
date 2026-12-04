# Testing Shoggoth

Shoggoth uses four test layers, from quickest to slowest. The first two layers run on every push and pull request (`.github/workflows/test.yml`).

| Layer | What it checks | Where | Requirements |
| --- | --- | --- | --- |
| Python tests | Server, engines, downloads, gateway, LAN sharing, speech, attachments, Pi packages, and documentation links, against fake servers on `127.0.0.1` | `tests/test_*.py` | Python 3.12. No network, no GPU. |
| Page tests | Each screen opens in jsdom against recorded answers (`tests/ui/api.json`), recordings still match the real server, and agent extensions behave as expected | `tests/ui/*.test.mjs`, `tests/test_fixture_contract.py` | Node 22 and `npm ci --prefix tests/ui`. |
| The AppImage | A built AppImage starts, reports its version, serves the page, runs its llama.cpp, and stops cleanly | `packaging/check-appimage.sh` | A built AppImage. |
| A real model | Download from Hugging Face, load with processor-only llama.cpp, and get an answer | `packaging/check-real-model.py` | Internet and time for the download and run. |

## What gets a test

The suite is kept small, about 220 tests and about 1 minute to run. A test covers one of these areas.

- **Safety and security.** Access to the UI and gateway, path traversal protection, checksums, pairing and certificate pins, file execution prevention, and engine ownership rules.
- **User work and settings.** Job work copies must not overwrite user edits. Concurrent settings changes must not lose data.
- **Core components.** Downloads, llama.cpp, connected servers, Pi packages, jobs, speech, and web search must work once and fail cleanly once.
- **Regression.** A bug that occurred gets a test.

Wording, layout, and implementation details that are not behavior contracts are not tested. Every screen must still open without script errors (`tests/ui/smoke.js`). Agent extensions (approval gate, `save_skill`, `propose_job`, and web search) keep tests in `tests/ui`.

Run the commands that CI runs:

```bash
npm ci --prefix tests/ui
python3 -W ignore -m unittest discover tests
```

The Python suite runs page tests too. A new `tests/ui/*.test.mjs` file is picked up without listing it.

## Recorded answers

Page tests use `tests/ui/api.json`. `tests/test_fixture_contract.py` starts the real server on a throwaway profile and fails in these cases:

- A recorded answer has keys that the real answer does not have.
- The page calls a `/ui` route that the server does not provide.
- The page calls an `/api` route that the gateway does not forward.

When it fails, record answers again from a running Shoggoth (`node tests/ui/smoke.js --record URL TOKEN`) or fix the page.

## Releases

A `v*` tag runs `.github/workflows/release.yml`. It runs tests, builds, checks that the tag and app version agree, runs `check-appimage.sh`, and creates the release. A tag with a hyphen (`v5.0.0-beta`) becomes a pre-release.

## Nightly

`.github/workflows/real-model.yml` builds the AppImage and runs `check-real-model.py` with SmolLM2-135M and with the recommended small pick (LFM3-Omni-2B). It runs every night and on manual trigger. A failure can come from Hugging Face or a moved file. Read the log before you change code.
