# eSim Tool Manager — design document

FOSSEE Winter Internship 2026, eSim Screening Task 5.

## Scope

This prototype addresses installation management, update/upgrade, generic
configuration, and dependency checking. It registers ngspice, KiCad, GHDL,
and Icarus Verilog. A persistent action log supports the command-line UI.
A GUI and macOS package management are outside this build. It does not read
or write eSim's internal configuration.

## Architecture

| Module | Responsibility |
| --- | --- |
| `registry.py` | Tool names, executable version commands/regexes, companion commands, and apt, Chocolatey, or WinGet package IDs. |
| `system.py` | Detect Linux distro or Windows and select an apt-supported path. |
| `installer.py` | Detect executables, install packages, query update candidates, and upgrade. |
| `dependencies.py` | Inspect recursive apt dependencies, linked libraries, companion commands, minimum versions, and explicit repair actions. |
| `known_issues.py` | Advisory Ubuntu compatibility rules and remediation text. |
| `config.py` | Validate and atomically store preferences, render env exports, and optionally update bash/zsh rc files. |
| `actions.py` | Append and read timestamped JSON Lines action records. |
| `cli.py` | Parse `check`, `install`, `update`, `doctor`, `report`, `config`, and `log`; render results and coordinate path saves. |
| `__main__.py` / `pyproject.toml` | Module invocation and installable `esim-tool-manager` console command. |

`check_tool()` uses `shutil.which()` and a version command, matching each
`ToolSpec` regex against combined stdout/stderr. Missing or unparseable
executables are reported without crashing. `check_all()` applies this to every
registered tool.

For installation, apt uses `apt-get install -y PACKAGE` or
`PACKAGE=VERSION`. The exact version form is verified with `dpkg-query`; an
unpinned install verifies the package status. On Windows, Chocolatey manages
three registered packages and WinGet manages GHDL. An exact Windows package
version can be requested. Chocolatey is verified through its installed-package
list; WinGet is checked against the executable's numeric upstream version,
which cannot prove a package-specific build revision. Package
manager command failure or verification mismatch returns failure.

For updates, Linux reads both `Installed:` and `Candidate:` from
`apt-cache policy`. An executable installed outside apt is skipped. For an
apt-managed executable, `dpkg --compare-versions` compares full Debian package
versions, including packaging revisions. Windows uses Chocolatey's
machine-readable remote search and installed-package list, or WinGet's `show`
command for GHDL. WinGet's human-readable output has no stable machine format
contract; an unrecognized version line yields unknown. Updates use
`apt-get install --only-upgrade`, `choco upgrade`, or `winget upgrade`.
The CLI reports the candidate before acting and skips current or unknown
packages. Dry run still queries versions but does not run the upgrade.

`doctor` checks each executable and any requested `--minimum TOOL=VERSION`.
On apt-based Linux, it confirms the tool is apt-managed, parses recursive
`Depends`/`PreDepends` groups from `apt-cache depends --recurse --important`,
and checks package states with `dpkg-query`. On Linux it checks linked shared
libraries with `ldd` even for tools installed outside apt. Registered
companion commands such as `vvp` are checked on all platforms.
Alternatives count as satisfied when any real alternative is installed.
Virtual package names are checked against apt's installed providers; unresolved
virtual dependencies are marked unknown. apt itself resolves
the package graph during installation.
`doctor --fix` explicitly installs missing tools or unambiguous missing apt
packages; it does not choose an alternative or modify anything without that
flag. Missing runtime libraries or companion commands without a clear apt
package mapping remain diagnostic rather than triggering a guessed repair.
After a real repair, `doctor` reruns the check and returns a failure status if
the tool is still missing, incompatible, or unknown. A dry run only previews
the command.
Known Ubuntu compatibility issues remain advisory.

`report` combines executable status, dependency results, and known issues in
plain text or JSON. `check --updates` and `report --updates` add package
candidate status on request; these queries never change packages. Version
minima are user-supplied because this prototype has no validated
eSim-specific minimum-version matrix.

`config.py` stores per-tool executable paths and preferred package versions
in `~/.config/esim-tool-manager/config.json`. Its writes are atomic. A saved
executable path takes precedence in `check_tool()`, with a safe fallback to
`PATH` when unusable. After a successful real package action, the CLI detects
and saves the executable path if available; dry runs never save a path. The CLI
uses a preferred version for installation and skips routine updates to a
pinned tool unless `--ignore-pin` is supplied. `check`, `report`, and update
checks refresh a UTC last-checked timestamp. A standalone env file is the
default configuration output. An rc edit requires `config export --apply`,
uses a replaceable marked block, and preserves unrelated rc content. The
action log records attempted installs, updates, repairs, and configuration
changes with outcomes.

## Component interaction and configuration boundary

The CLI selects a `ToolSpec` from the registry, loads its saved preference,
asks `system.py` which OS is running, and delegates package actions to
`installer.py`. After an install, the installer verifies package state. A
later `check` reads the executable version and path; `doctor` checks its
dependencies; `report` combines tool status with known-issue rules. `update`
obtains a candidate before calling the upgrade command and respects a saved
version pin. `config set --detect` can store a checked executable path, while
`config export` turns saved paths into generic environment exports.

The environment variables are **not** an eSim integration contract. eSim's
actual internal settings format has not been established, so this prototype
does not invent one. The user can inspect and source the env file, or
explicitly request a shell rc update. This is the boundary between verified
generic path management and future eSim-specific integration.

## Validation boundary

Executed on Ubuntu 26.04/Python 3.14.4: the full mocked pytest suite;
read-only `check`, `doctor`, and `report --json`; install/update dry runs;
`apt-cache policy ngspice`, recursive `apt-cache depends` output, and direct
`dpkg-query` inspection. A real apt install of `iverilog` 12.0-3 completed.
The CLI detected it, `doctor --tool iverilog` reported healthy checked
dependencies, and a small Verilog program compiled with `iverilog` and ran
with `vvp`. A real `apt-get install --only-upgrade -y iverilog` command ran;
apt found it already current, so this verified the no-op upgrade case rather
than a version-changing upgrade. The CLI's real
`doctor --tool ngspice --fix` path installed `ngspice` 45.2+ds-1. The CLI
then detected it, `doctor --tool ngspice` reported healthy checked
dependencies, and a batch RC simulation completed with 59 data rows.
`doctor --fix --dry-run` is safe to run without changing packages.
The GitHub Actions workflow passed all 108 tests on Ubuntu/Python 3.10, 3.11,
and 3.12, including package installation and a console entry point smoke check.
The [validation report](validation-report.md) links the completed run.
Windows Chocolatey/WinGet paths were tested
with mocks only; a real Windows machine is required to verify package feeds,
installation behavior, PATH refresh, and GUI-free execution there. No macOS
backend has been implemented.
Configuration set/export/apply and action logging were exercised through the
real CLI with an isolated temporary HOME. The standalone env file and marked
shell rc block were inspected; no real user shell file was edited.
The installable console entry point was exercised in a temporary virtual
environment using an editable install without build isolation.

The Windows commands and package IDs were checked against
[Chocolatey's install documentation](https://docs.chocolatey.org/en-us/choco/commands/install/),
[Chocolatey's version 2 migration guide](https://docs.chocolatey.org/en-us/guides/upgrading-to-chocolatey-v2-v6/),
[Microsoft's WinGet install documentation](https://learn.microsoft.com/en-us/windows/package-manager/winget/install),
and the [Chocolatey package index](https://community.chocolatey.org/packages).
The GHDL WinGet ID is implemented from published package listings but still
requires real Windows verification.

## Design decisions

- Package actions use argument lists rather than a shell, avoiding command
  interpolation from package names or version strings.
- Update checks establish that an executable belongs to the selected package
  manager before upgrading it. Unknown candidates remain unknown; the CLI
  does not turn parser failures into claims that a tool is current.
- Config writes are atomic, malformed prior configs are preserved, and the
  default export is a standalone file. A shell rc edit is explicit and
  idempotent. This keeps user configuration reviewable and reversible.
- The action log records outcomes for package and config actions. Dry runs
  are labeled as dry runs, so the log does not present previews as installs.

## Remaining limits

- Recursive apt and linked-library inspection cannot prove that libraries
  loaded only by a particular simulation, plugins, or optional project assets
  are healthy. `doctor` reports unknown when it cannot verify a dependency.
- Package versions from an executable can differ from versions registered in
  a package manager. The update path refuses to infer a managed apt/Chocolatey
  installation when those versions disagree.
- WinGet candidate parsing is intentionally conservative because its display
  format is not documented as machine-readable.
- A real Windows host and the configured package feeds are needed to confirm
  the Windows implementation. Linux installs were run only for ngspice and
  Icarus Verilog; KiCad/GHDL and a version-changing upgrade remain untested.
