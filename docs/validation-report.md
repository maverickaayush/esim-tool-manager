# eSim Tool Manager — validation report

FOSSEE Winter Internship 2026, eSim Screening Task 5.

Recorded on 23 November 2026. The [design document](design-document.md)
describes the architecture; the [README](../README.md) provides execution
and testing instructions.

## Automated tests and packaging

[GitHub Actions run 45226768499](https://github.com/maverickaayush/esim-tool-manager/actions/runs/45226768499)
completed successfully for commit `fd94b66eab7fc1020817f37a1834ca9f786aa74c`.
All jobs ran on `ubuntu-latest`. Package-manager calls in the unit tests are
mocked: these jobs do not install the four external tools.

Actual pytest summary lines from the completed jobs:

```text
Python 3.10: ============================= 108 passed in 0.45s ==============================
Python 3.11: ============================= 108 passed in 0.43s ==============================
Python 3.12: ============================= 108 passed in 0.58s ==============================
```

Every job also ran `python3 -m pip install .`, changed to the runner's temporary
directory, and successfully ran `esim-tool-manager --help`. This checks that
the installed command works independently of the source working directory.

The latest local suite ran on Ubuntu 26.04/Python 3.14.4:

```text
python3 -m pytest tests/ -v
============================= 108 passed in 0.20s ==============================
```

## Real execution evidence

| Operation | Observed result |
| --- | --- |
| Icarus Verilog installation, run by the user with apt | Installed `iverilog` package `12.0-3`. |
| Icarus Verilog compilation and runtime | A small Verilog example compiled and ran with `vvp`. |
| Icarus Verilog `apt-get install --only-upgrade` | Completed successfully; package was already current. |
| CLI `doctor --tool ngspice --fix` | Installed `ngspice` package `45.2+ds-1`. |
| ngspice dependency check and batch simulation | Checked dependencies were healthy; RC simulation produced 59 data rows. |
| Configuration set/export/apply and action history | Exercised with a temporary HOME; inspected exported env file and shell rc block. |
| Update candidates on 23 November | Installed ngspice and Icarus package versions equal their apt candidates. |

## Remaining verification limits

- KiCad and GHDL have apt candidates, but their real installation checks are
  pending local sudo authentication. They are not claimed as live verified.
- No newer apt candidate is available for the two installed registered tools;
  a real version-changing upgrade has not been exercised. Mocked tests cover
  available upgrades, package revision comparisons, errors, and current versions.
- Windows Chocolatey/WinGet paths have mocked tests only. No Windows CI job ran.
- Dependency inspection covers recursive required apt dependencies, linked
  libraries, and registered companion commands. It cannot prove every optional
  plugin or library loaded dynamically by a particular project is usable.
- Generic path/environment configuration is tested. eSim's internal settings
  format is not managed by this prototype.
