# eSim Tool Manager

Python CLI for FOSSEE Winter Internship 2026, eSim Screening Task 5. This
prototype covers installation, updates, generic configuration, and dependency
checking for ngspice, KiCad, GHDL, and Icarus Verilog. It also keeps an action
history. Runtime dependencies are Python's standard library only.

## Supported environments

- Python 3.10 or newer.
- Debian/Ubuntu-family Linux: apt installation, exact apt package version
  selection, update checks, upgrades, recursive apt dependency checks, and
  dynamic-library checks.
- Windows: Chocolatey packages for ngspice, KiCad, and Icarus Verilog; WinGet
  for GHDL. Commands are implemented and mocked in tests, but have not been
  run on a real Windows machine. Install Chocolatey and WinGet first as needed.
- Other systems: read-only executable checks; package actions report an error.

## Run and test

Download or extract the project, then open a terminal in its parent directory.
On Debian/Ubuntu, install Python 3.10+ and run:

```bash
cd esim-tool-manager
python3 -m esim_tool_manager.cli check
python3 -m pip install -r requirements.txt
python3 -m pytest tests/ -v
```

For an `esim-tool-manager` command in a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
esim-tool-manager check
```

The editable install uses setuptools only while building the package. Runtime
dependencies remain standard-library only. You can also run
`python3 -m esim_tool_manager` without installing the package.

For Windows, install [Python 3.10+](https://www.python.org/downloads/windows/),
open PowerShell in the project root, and run:

```powershell
py -3 -m esim_tool_manager.cli check
py -3 -m pip install -r requirements.txt
py -3 -m pytest tests/ -v
```

`pytest` is needed only for tests. Package actions on Linux require apt and
sudo. On Windows, install [Chocolatey CLI](https://docs.chocolatey.org/en-us/choco/setup/)
for ngspice/KiCad/Icarus Verilog and ensure
[WinGet](https://learn.microsoft.com/en-us/windows/package-manager/winget/)
is available for GHDL. Confirm those commands are on `PATH` with `choco -?`
and `winget --version` before using `install` or `update`. The GitHub Actions
workflow runs tests on Ubuntu with Python 3.10, 3.11, and 3.12.

## Commands

| Command | Action |
| --- | --- |
| `check` | Show the executable version and path of all four tools. |
| `check --updates` | Also show update availability and package candidates. |
| `install TOOL` | Install a registered package. |
| `install --all` | Install all four packages. |
| `install TOOL --version VERSION` | Request and verify an exact package version. |
| `install TOOL --dry-run` | Print the installation command without running it. |
| `update TOOL` | Check the package candidate and upgrade if newer. |
| `update --all` | Check and upgrade all four tools. |
| `update TOOL --dry-run` | Query versions and preview the upgrade command. |
| `doctor` | Report missing tools, recursive apt dependencies, linked libraries, companion commands, version requirements, and known issues. |
| `doctor --minimum TOOL=VERSION` | Warn if a tool is below a user-supplied minimum. Repeat this option for multiple tools. |
| `doctor --tool TOOL` | Check or repair only one registered tool. |
| `doctor --fix` | Install missing tools or unambiguous missing apt dependencies. |
| `doctor --fix --dry-run` | Preview repair commands. |
| `report [--json] [-o FILE]` | Print or write a combined tool, dependency, and known-issue report. |
| `report --updates` | Include package candidate and update fields in the report. |
| `report --minimum TOOL=VERSION` | Include a version requirement in the report. |
| `config show` | Print saved paths, preferred versions, and last-checked time. |
| `config set TOOL --detect` | Save the detected executable path. |
| `config set TOOL --path PATH` | Save an explicit executable path. |
| `config set TOOL --version VERSION` | Pin the preferred package version used by later installs. |
| `config export [-o FILE]` | Write a standalone sourceable env file. |
| `config export --apply` | Also update the detected bash/zsh rc file. |
| `log [--limit N] [--json]` | Show timestamped install, update, repair, and config actions. |

Examples:

```bash
python3 -m esim_tool_manager.cli install ngspice --dry-run
python3 -m esim_tool_manager.cli install ngspice --version 45.2+ds-1
python3 -m esim_tool_manager.cli update --all --dry-run
python3 -m esim_tool_manager.cli doctor --minimum ngspice=42 --fix --dry-run
python3 -m esim_tool_manager.cli report --json -o report.json
python3 -m esim_tool_manager.cli check --updates
python3 -m esim_tool_manager.cli config set ngspice --detect --version 45.2+ds-1
python3 -m esim_tool_manager.cli config export
python3 -m esim_tool_manager.cli log --limit 10
```

On apt-based Linux, real install/update/repair commands invoke `sudo`.
`--dry-run` does not execute those commands. `update` skips packages it cannot
confirm as package-manager managed and returns status 1 for an unknown
candidate. Refresh apt's package indexes separately with `sudo apt-get update`
when you need current repository information. Exact versions must exist in the
configured package source. A pinned install is verified after the command;
a mismatch returns failure. For GHDL on Windows, WinGet verification compares
only the executable's numeric upstream version, not package build revisions.

## Configuration and action history

Preferences are stored at `~/.config/esim-tool-manager/config.json`, with a
per-tool executable path, optional preferred package version, and a UTC
last-checked timestamp. After a successful real install, update, or repair,
the manager detects and saves the executable path when it can. `check` tries
a saved executable path first and falls back to `PATH` if that path is
unavailable or not executable. A saved version is used by `install` unless an
explicit `--version` overrides it. `update` skips pinned tools; use
`--ignore-pin` when you deliberately want the latest candidate.

`config export` writes `~/.config/esim-tool-manager/esim-tool-manager.env` by
default. It contains generic `TOOL_PATH` and `PATH` exports and can be sourced
from a POSIX shell. It does **not** edit your shell rc file. Only
`config export --apply` updates `~/.bashrc` or `~/.zshrc`, chosen from `$SHELL`.
That operation uses a marked block so a later apply replaces its own entries
without duplicating them. It refuses an incomplete block or unsupported shell.
On Windows, save preferences with `config set/show`; shell export/apply is
POSIX-only and has not been validated in a Windows shell. The tool does not
know or modify eSim's internal settings format.

Actions are appended to `~/.config/esim-tool-manager/actions.log` with UTC
timestamps, including automatic path saves. `log` prints recent entries;
`log --json` is available for scripts. Configuration and log files use
user-only permissions when created.

The dependency checker walks required apt dependencies recursively, checks
linked shared libraries with `ldd`, and checks registered companion commands
(currently `vvp` for Icarus Verilog). It reports unknown for tools installed
outside apt, virtual dependencies it cannot resolve, inconclusive `ldd`
results, and non-apt package graphs. This cannot discover libraries loaded
only during particular simulations, plugins, or optional project assets.
Installed packages that satisfy a virtual dependency through `Provides` are
recognized using apt's provider metadata.
`doctor --fix` never chooses between package alternatives automatically.
Missing shared libraries or companion commands are reported for manual
investigation when no unambiguous apt package repair can be inferred. After
a real repair, `doctor` checks the tool again and returns failure if the issue
remains. Dry runs preview the command without making or verifying a change.
No eSim internal settings file is read or written.

## Validation

The full mocked test suite and read-only CLI commands were run on Ubuntu
26.04/Python 3.14.4 during this build. Local `apt-cache policy ngspice` and
`apt-cache depends --recurse --important iverilog` output informed the apt
parsers. A real `iverilog` 12.0-3 package install completed, and a tiny Verilog
program compiled and ran with `vvp`. `apt-get install --only-upgrade -y
iverilog` also ran; apt reported it already current, so no version-changing
upgrade was available. The real `doctor --tool ngspice --fix` path installed
`ngspice` 45.2+ds-1, which passed package and dependency checks and ran a
batch RC simulation. Configuration set/export/apply and action logging were
also exercised with a temporary HOME; the real shell rc file was not touched.
Windows command paths are
implemented to documented Chocolatey/WinGet command syntax and covered by
mocked tests, but remain unverified on a real Windows machine.
GitHub Actions passed all 108 tests on Python 3.10, 3.11, and 3.12 and verified
the installed console command on each version. See the
[validation report](docs/validation-report.md) for the run link and results,
and [the design document](docs/design-document.md) for the verification boundary.
