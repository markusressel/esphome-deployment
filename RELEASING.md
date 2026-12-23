# Releasing esphome-deployment

Tags are the bare version, e.g. `0.2.0` (no `v`), and must be the version in `pyproject.toml`. Releases are cut with
releasekit, the maintainer's release tool, configured in [`releasekit.toml`](releasekit.toml).

1. **Write the release notes.** This collects the changes since the last release, with a guide for the notes:

   ```shell
   releasekit release changes -o /tmp/changes.md
   ```

   Write `/tmp/notes.md` from it: a few sentences on the highlights, then `### Upgrade notes`, `### Added`, `### Fixed` and
   the other headings of Keep a Changelog that apply. Without notes, the release gets GitHub's list of the pull requests.

2. **Prepare** on an up-to-date `main` without local changes. It proposes the version, sets it in `pyproject.toml`, and
   commits and pushes that after you confirm:

   ```shell
   releasekit release prepare --notes /tmp/notes.md
   ```

3. **Publish** once CI has passed for that commit:

   ```shell
   releasekit release publish 0.2.0 --notes /tmp/notes.md
   ```

   It creates the GitHub release after you confirm, which creates the tag. The tag starts the workflows
   [Upload Python Package](.github/workflows/python_publish.yaml) (PyPI) and
   [Docker Image](.github/workflows/dockerx-latest.yml).

PyPI accepts the upload by [trusted publishing](https://docs.pypi.org/trusted-publishers/), without a password. It has to be set
up once, in the settings of the project on PyPI: owner `markusressel`, repository `esphome-deployment`, workflow
`python_publish.yaml`, no environment.
