# River CLI

A Python coding agent with a minimal terminal UI, one Code Mode tool, and a single-file release. Give River a task, then review what actually changed instead of scrolling through command output.

[Install](#install) · [First run](#first-run) · [Releases](https://github.com/Gl1ch5/river-cli/releases) · [Русская документация](docs/guide.md)

## Install

Paste the **same command** into PowerShell on Windows or a shell on Linux or Termux. It requires Git and an internet connection:

~~~text
git -c 'alias.r=!f() { IFS=; set -f; d=$(mktemp -d) || return; git clone -q --depth 1 -b v1.0.0 https://github.com/Gl1ch5/river-cli.git $d && (cd $d && case $(uname -s) in MINGW*|MSYS*|CYGWIN*) powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File install.ps1;; *) sh install.sh;; esac); s=$?; rm -rf -- $d; return $s; }; f' r
~~~

The command downloads the tagged release and picks the installer for your platform. If Python 3.10+ is missing, the installer tries WinGet on Windows, the system package manager on Linux, or `pkg` on Termux. Linux may ask for administrator approval to install Python. River itself has no required pip packages.

**Already have Python?** Download [cli.py](https://raw.githubusercontent.com/Gl1ch5/river-cli/v1.0.0/release/cli.py) and run `python cli.py --demo --details` without installing anything. Use `python3` or `py -3` if that is how your system exposes Python. The [installer ZIP](https://github.com/Gl1ch5/river-cli/releases/download/v1.0.0/River-Install.zip) is also available for manual installation.

## First run

Open a new terminal after installation:

~~~sh
river --demo --details
~~~

The demo needs no API key or network. It creates and checks an `index.html` in a temporary directory, then shows the resulting diff.

For real work, run `river` from a project you trust. Use `/provider` to enter the base URL and key for a Chat Completions-compatible API with tool calling. Use `/models` to browse the provider’s catalog, or `/model ID` to enter an ID manually. Then describe the change you want. Press **Tab** to expand the script, output, and diff.

> [!WARNING]
> River runs model-generated commands with your account’s permissions, without a sandbox or per-command approval. Use a trusted project and API, never run it as an administrator, and use an isolated copy for experiments. Project context and tool results are sent to the configured provider.

## What River does

| Feature | How it works |
| --- | --- |
| Code Mode | One tool can run a short shell command or a multi-step script. The model gets a compact result; you can inspect the complete run in the TUI. |
| Project context | River reads `AGENTS.md` and can update its own notes block without replacing your instructions. |
| Providers and models | Create profiles, discover models from the API, select several, or enter an ID by hand. API keys stay in the session by default; system keyring storage is optional. |
| Sync and updates | Use `/sync` with your own WebDAV server. Keys are not synced. `/update` checks the expected SHA-256 and keeps a backup. |
| Non-interactive use | Use `river --plain` or `river --ask "your task"`. |

## Build and test

~~~sh
python3 build.py
python3 -m unittest discover -s tests -v
~~~

The source modules live in `src/`. The build produces a standalone `release/cli.py`, its checksum, and distribution archives.

The Linux install, PATH handling, terminal UI, and mock provider flow were tested. PowerShell syntax was checked statically, and Termux package selection was simulated. The installation has not been run on a Windows machine or an Android device. Live external model providers were not part of the test suite.
