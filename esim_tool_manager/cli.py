"""
Command-line interface for the eSim Tool Manager.

Commands:
  check            Check installed status/version of every registered tool.
  install <name>   Install or upgrade one tool (or --all for every tool).
  update <name>    Check package candidates and upgrade one tool (or --all).
  doctor           Check tools, dependencies, minimum versions, and known issues.
  report [--json]  Write a combined check+doctor report to stdout or a file.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from dataclasses import asdict
from pathlib import Path

from .actions import recent_actions, record_action
from .config import apply_shell_rc, load_config, mark_checked, set_tool_preference, shell_rc_path, write_env_file
from .installer import check_all, check_for_update, check_tool, install_tool, update_tool
from .dependencies import check_dependencies, repair_dependencies
from .known_issues import applicable_issues
from .registry import TOOLS
from .system import detect_os

logger = logging.getLogger("esim_tool_manager")


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(levelname)s: %(message)s",
    )


def _record_check_time() -> None:
    """Keep read-only status commands usable if config storage is unavailable."""
    try:
        mark_checked()
    except (OSError, ValueError) as exc:
        logger.warning("Could not store last-checked timestamp: %s", exc)


def _remember_tool_path(spec) -> None:
    """Save a verified executable path after a successful package action."""
    checked = check_tool(spec)
    if checked.executable_path is None:
        logger.warning("Could not detect %s path after package action", spec.name)
        return
    try:
        set_tool_preference(spec.name, install_path=checked.executable_path)
    except (OSError, ValueError) as exc:
        logger.warning("Could not save %s path: %s", spec.name, exc)
        record_action("config-auto", spec.name, "failed", str(exc))
        return
    record_action("config-auto", spec.name, "ok", checked.executable_path)


def cmd_check(args: argparse.Namespace) -> int:
    results = check_all()
    any_missing = False
    specs = {spec.name: spec for spec in TOOLS}
    for r in results:
        update_note = ""
        if args.updates:
            if r.installed and r.tool in specs:
                update = check_for_update(specs[r.tool])
                availability = "unknown" if not update.candidate_version or not update.installed_version else ("yes" if update.update_available else "no")
                update_note = f" update={availability} candidate={update.candidate_version or 'unknown'}"
            else:
                update_note = " update=unknown candidate=unknown"
        if r.installed:
            print(f"[OK]      {r.tool:<10} version={r.version or 'unknown'} path={r.executable_path}{update_note}")
        else:
            any_missing = True
            print(f"[MISSING] {r.tool:<10} not found on PATH{update_note}")
    _record_check_time()
    return 1 if any_missing else 0


def cmd_install(args: argparse.Namespace) -> int:
    os_info = detect_os()
    config = load_config()
    targets = TOOLS if args.all else [t for t in TOOLS if t.name == args.tool]
    if not targets:
        print(f"Unknown tool: {args.tool}. Known tools: {[t.name for t in TOOLS]}")
        return 2

    ok = True
    for spec in targets:
        print(f"Installing/upgrading {spec.name} ...")
        kwargs = {"os_info": os_info, "dry_run": args.dry_run}
        preference = config.tools.get(spec.name)
        version = args.version or (preference.preferred_version if preference else None)
        if version:
            kwargs["version"] = version
        success = install_tool(spec, **kwargs)
        if success and not args.dry_run:
            _remember_tool_path(spec)
        record_action("install", spec.name, "dry-run" if args.dry_run and success else ("ok" if success else "failed"),
                      f"version={version or 'latest'}")
        ok = ok and success
    return 0 if ok else 1


def cmd_update(args: argparse.Namespace) -> int:
    os_info = detect_os()
    config = load_config()
    targets = TOOLS if args.all else [t for t in TOOLS if t.name == args.tool]
    if not targets:
        print(f"Unknown tool: {args.tool}. Known tools: {[t.name for t in TOOLS]}")
        return 2

    ok = True
    for spec in targets:
        preference = config.tools.get(spec.name)
        if preference and preference.preferred_version and not args.ignore_pin:
            print(f"{spec.name}: pinned to {preference.preferred_version}; update skipped")
            record_action("update", spec.name, "skipped", "preferred version pin")
            continue
        status = check_for_update(spec)
        if status.candidate_version is None:
            print(f"{spec.name}: candidate version unknown; update skipped")
            record_action("update", spec.name, "skipped", "candidate unknown")
            ok = False
        elif status.installed_version is None:
            print(f"{spec.name}: installed version unknown; update skipped")
            record_action("update", spec.name, "skipped", "installed version unknown")
            ok = False
        elif status.update_available:
            print(f"{spec.name}: {status.installed_version} -> {status.candidate_version} available")
            success = update_tool(spec, os_info=os_info, dry_run=args.dry_run)
            if success and not args.dry_run:
                _remember_tool_path(spec)
            record_action("update", spec.name, "dry-run" if args.dry_run and success else ("ok" if success else "failed"),
                          f"{status.installed_version} -> {status.candidate_version}")
            ok = ok and success
        else:
            print(f"{spec.name}: already up to date")
            record_action("update", spec.name, "skipped", "already up to date")
    _record_check_time()
    return 0 if ok else 1


def cmd_doctor(args: argparse.Namespace) -> int:
    os_info = detect_os()
    print(f"Detected OS: {os_info.system} {os_info.distro_id or ''} {os_info.distro_version or ''}".strip())

    minimums = _minimums(args.minimum)
    print("\nTool dependencies:")
    repair_ok = True
    targets = [spec for spec in TOOLS if args.tool is None or spec.name == args.tool]
    for spec in targets:
        result = check_dependencies(spec, os_info=os_info, minimum_version=minimums.get(spec.name))
        detail = f" ({result.detail})" if result.detail else ""
        missing = f"; missing: {', '.join(result.missing_packages)}" if result.missing_packages else ""
        libraries = f"; missing libraries: {', '.join(result.missing_libraries)}" if result.missing_libraries else ""
        commands = f"; missing commands: {', '.join(result.missing_commands)}" if result.missing_commands else ""
        print(f"- {spec.name}: {result.status}{detail}{missing}{libraries}{commands}")
        if args.fix:
            attempted = False
            success = True
            if not result.installed:
                attempted = True
                success = install_tool(spec, os_info=os_info, dry_run=args.dry_run)
            elif result.missing_packages:
                attempted = True
                success = repair_dependencies(result, os_info=os_info, dry_run=args.dry_run)
            elif result.status != "ok":
                print(f"  No automatic repair is available for {spec.name}: {result.detail or result.status}")
                success = False
            if attempted and success and not args.dry_run:
                verified = check_dependencies(spec, os_info=os_info, minimum_version=minimums.get(spec.name))
                print(f"  After repair: {verified.status}")
                success = verified.status == "ok"
                if success:
                    _remember_tool_path(spec)
            if attempted:
                record_action("repair", spec.name,
                              "dry-run" if args.dry_run and success else ("ok" if success else "failed"),
                              result.detail)
            repair_ok = repair_ok and success

    issues = applicable_issues(os_info)
    if not issues:
        print("No known compatibility issues registered for this environment.")
        return 0 if repair_ok else 1

    print(f"\n{len(issues)} known issue(s) may affect this environment:\n")
    for issue in issues:
        print(f"- [{issue.issue_id}] {issue.title}")
        print(f"  {issue.description}")
        print(f"  Suggested remediation: {issue.remediation}\n")
    return 0 if repair_ok else 1


def cmd_report(args: argparse.Namespace) -> int:
    os_info = detect_os()
    results = check_all()
    issues = applicable_issues(os_info)
    minimums = _minimums(args.minimum)
    dependencies = [
        check_dependencies(spec, checked=result, os_info=os_info, minimum_version=minimums.get(spec.name))
        for spec, result in zip(TOOLS, results)
    ]

    data = {
        "os": {
            "system": os_info.system,
            "distro_id": os_info.distro_id,
            "distro_version": os_info.distro_version,
        },
        "tools": [
            {"name": r.tool, "installed": r.installed, "version": r.version}
            for r in results
        ],
        "known_issues": [
            {"id": i.issue_id, "title": i.title, "remediation": i.remediation}
            for i in issues
        ],
        "dependencies": [
            {"tool": d.tool, "status": d.status, "missing_packages": d.missing_packages,
             "missing_libraries": d.missing_libraries,
             "missing_commands": d.missing_commands,
             "incompatible_version": d.incompatible_version, "detail": d.detail}
            for d in dependencies
        ],
    }
    if args.updates:
        data["updates"] = [
            asdict(check_for_update(spec)) if result.installed else
            {"tool": spec.name, "installed_version": None, "candidate_version": None, "update_available": False}
            for spec, result in zip(TOOLS, results)
        ]
    _record_check_time()

    text = json.dumps(data, indent=2) if args.json else _render_text_report(data)
    if args.output:
        try:
            with open(args.output, "w", encoding="utf-8") as fh:
                fh.write(text)
        except OSError as exc:
            logger.error("Could not write report %s: %s", args.output, exc)
            return 1
        print(f"Report written to {args.output}")
    else:
        print(text)
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    """Manage generic paths and version preferences without eSim internals."""
    try:
        if args.config_command == "show":
            print(json.dumps(asdict(load_config()), indent=2, sort_keys=True))
            return 0
        if args.config_command == "set":
            install_path = args.path
            if args.detect:
                spec = next(spec for spec in TOOLS if spec.name == args.tool)
                checked = check_tool(spec)
                install_path = checked.executable_path
                if install_path is None:
                    print(f"{args.tool}: executable not found on PATH")
                    return 1
            if install_path is None and args.version is None:
                print("Specify --path, --detect, or --version")
                return 2
            set_tool_preference(args.tool, install_path, args.version)
            record_action("config-set", args.tool, "ok", "path/version preference updated")
            print(f"Saved preferences for {args.tool}")
            return 0
        config = load_config()
        if args.apply:
            if not any(preference.install_path for preference in config.tools.values()):
                raise ValueError("No tool paths configured; save or detect a path before --apply")
            shell_rc_path()
        output = write_env_file(config, Path(args.output).expanduser() if args.output else None)
        print(f"Environment file written to {output}")
        record_action("config-export", "all", "ok", str(output))
        if args.apply:
            rc = apply_shell_rc(config)
            record_action("config-apply", "all", "ok", str(rc))
            print(f"Shell configuration updated: {rc}")
        return 0
    except (OSError, ValueError) as exc:
        logger.error("Configuration action failed: %s", exc)
        action = "config-apply" if args.config_command == "export" and args.apply else "config-set"
        record_action(action, getattr(args, "tool", "all"), "failed", str(exc))
        return 1


def cmd_log(args: argparse.Namespace) -> int:
    entries = recent_actions(args.limit)
    if args.json:
        print(json.dumps(entries, indent=2))
    elif not entries:
        print("No actions recorded yet.")
    else:
        for entry in entries:
            print(f"{entry['at']} {entry['action']:<14} {entry['tool']:<10} {entry['outcome']} {entry.get('detail', '')}")
    return 0


def _render_text_report(data: dict) -> str:
    lines = ["eSim Tool Manager Report", "=" * 24, ""]
    os_ = data["os"]
    lines.append(f"OS: {os_['system']} {os_.get('distro_id') or ''} {os_.get('distro_version') or ''}".strip())
    lines.append("")
    lines.append("Tools:")
    for t in data["tools"]:
        status = "OK" if t["installed"] else "MISSING"
        lines.append(f"  - {t['name']}: {status} (version: {t['version'] or 'unknown'})")
    if "updates" in data:
        lines.append("")
        lines.append("Updates:")
        for update in data["updates"]:
            availability = "unknown" if not update["candidate_version"] or not update["installed_version"] else ("yes" if update["update_available"] else "no")
            lines.append(f"  - {update['tool']}: {availability} (candidate: {update['candidate_version'] or 'unknown'})")
    lines.append("")
    lines.append("Dependencies:")
    for d in data["dependencies"]:
        lines.append(f"  - {d['tool']}: {d['status']} ({d['detail'] or 'no issue found'})")
        for package in d["missing_packages"]:
            lines.append(f"    Missing apt package: {package}")
        for library in d["missing_libraries"]:
            lines.append(f"    Missing dynamic library: {library}")
        for command in d["missing_commands"]:
            lines.append(f"    Missing companion command: {command}")
    lines.append("")
    lines.append("Known issues for this environment:")
    if not data["known_issues"]:
        lines.append("  (none registered)")
    for i in data["known_issues"]:
        lines.append(f"  - {i['title']}")
        lines.append(f"    Remediation: {i['remediation']}")
    return "\n".join(lines)


def _minimums(values: list[str]) -> dict[str, str]:
    minimums: dict[str, str] = {}
    names = {spec.name for spec in TOOLS}
    for value in values:
        name, sep, version = value.partition("=")
        if not sep or name not in names or re.fullmatch(r"\d+(?:\.\d+)*", version) is None:
            raise ValueError(f"Invalid minimum version {value!r}; use TOOL=VERSION")
        minimums[name] = version
    return minimums


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="esim-tool-manager",
        description="Automated installation/update/dependency manager for eSim's external tools.",
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="Check installed status/version of every registered tool.")
    p_check.add_argument("--updates", action="store_true", help="Also query package update candidates.")

    p_install = sub.add_parser("install", help="Install a tool with the detected package manager.")
    group = p_install.add_mutually_exclusive_group(required=True)
    group.add_argument("tool", nargs="?", help="Tool name, e.g. ngspice")
    group.add_argument("--all", action="store_true", help="Install/upgrade every registered tool.")
    p_install.add_argument("--dry-run", action="store_true", help="Print the command without running it.")
    p_install.add_argument("--version", help="Install an exact package version (one tool only).")

    p_update = sub.add_parser("update", help="Check and upgrade a tool with the detected package manager.")
    update_group = p_update.add_mutually_exclusive_group(required=True)
    update_group.add_argument("tool", nargs="?", help="Tool name, e.g. ngspice")
    update_group.add_argument("--all", action="store_true", help="Check and upgrade every registered tool.")
    p_update.add_argument("--dry-run", action="store_true", help="Print the upgrade command without running it.")
    p_update.add_argument("--ignore-pin", action="store_true", help="Check and upgrade even if a preferred version is set.")

    p_doctor = sub.add_parser("doctor", help="Check tool dependencies and known compatibility issues.")
    p_doctor.add_argument("--minimum", action="append", default=[], metavar="TOOL=VERSION",
                          help="Require a minimum tool version; repeat for multiple tools.")
    p_doctor.add_argument("--tool", choices=[spec.name for spec in TOOLS],
                          help="Check or repair one registered tool.")
    p_doctor.add_argument("--fix", action="store_true", help="Install missing tools and unambiguous apt dependencies.")
    p_doctor.add_argument("--dry-run", action="store_true", help="Preview repair commands; requires --fix.")

    p_report = sub.add_parser("report", help="Write a combined check+doctor report.")
    p_report.add_argument("--json", action="store_true", help="Emit JSON instead of plain text.")
    p_report.add_argument("--updates", action="store_true", help="Include package update candidates.")
    p_report.add_argument("-o", "--output", help="Write to this file instead of stdout.")
    p_report.add_argument("--minimum", action="append", default=[], metavar="TOOL=VERSION",
                          help="Require a minimum tool version; repeat for multiple tools.")

    p_config = sub.add_parser("config", help="Manage generic tool paths and version preferences.")
    config_sub = p_config.add_subparsers(dest="config_command", required=True)
    config_sub.add_parser("show", help="Print saved preferences as JSON.")
    p_config_set = config_sub.add_parser("set", help="Save a tool path or preferred version.")
    p_config_set.add_argument("tool", choices=[spec.name for spec in TOOLS])
    path_group = p_config_set.add_mutually_exclusive_group()
    path_group.add_argument("--path", help="Executable path to save.")
    path_group.add_argument("--detect", action="store_true", help="Detect and save the executable on PATH.")
    p_config_set.add_argument("--version", help="Preferred package version for future installs.")
    p_config_export = config_sub.add_parser("export", help="Write a standalone shell env file.")
    p_config_export.add_argument("-o", "--output", help="Output path; defaults to the config directory.")
    p_config_export.add_argument("--apply", action="store_true", help="Also update the detected bash/zsh rc file.")

    p_log = sub.add_parser("log", help="Show recent install, update, repair, and configuration actions.")
    p_log.add_argument("--limit", type=int, default=20, help="Maximum entries to show (default: 20).")
    p_log.add_argument("--json", action="store_true", help="Emit JSON records.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "install" and args.all and args.version:
        parser.error("--version requires a single tool, not --all")
    if args.command in {"doctor", "report"}:
        try:
            _minimums(args.minimum)
        except ValueError as exc:
            parser.error(str(exc))
    if args.command == "doctor" and args.dry_run and not args.fix:
        parser.error("doctor --dry-run requires --fix")
    if args.command == "log" and args.limit < 1:
        parser.error("log --limit must be positive")
    _setup_logging(args.verbose)

    dispatch = {
        "check": cmd_check,
        "install": cmd_install,
        "update": cmd_update,
        "doctor": cmd_doctor,
        "report": cmd_report,
        "config": cmd_config,
        "log": cmd_log,
    }
    return dispatch[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
