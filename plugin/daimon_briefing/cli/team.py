"""`daimon team` verbs: stubs for removed team memory (#708 move).

Team memory (the shared git mirror and its sync) was removed. The three verbs
stay one more release with their old arguments so an old invocation, a host
rule file or an installed hook gets the explanation instead of an argparse
error. They open no store, spawn no git and exit 2.
"""

import functools
import sys

import daimon_briefing.cli as _cli


def _cmd_team_removed(args) -> int:
    """Stub for the removed team memory: one stderr line, exit 2."""
    print("daimon team: team memory was removed in this release; the team "
          "directory is no longer read, written or synced. Copy out what "
          "you want from it, then delete it.", file=sys.stderr)
    return 2


def register(sub, fmt) -> None:
    """Register the `team` parser family on the top-level subparsers."""
    p_team = sub.add_parser(
        "team",
        help="removed: team memory is gone",
        description="Team memory was removed in this release. These verbs "
                    "only say so and exit 2; their old arguments are still "
                    "accepted and ignored.",
    )
    team_sub = p_team.add_subparsers(dest="team_cmd", required=True)
    team_sub.add_parser = functools.partial(team_sub.add_parser, formatter_class=fmt)
    pt_init = team_sub.add_parser("init", help="removed: team memory is gone")
    pt_init.add_argument("remote_url", help="accepted and ignored")
    pt_init.set_defaults(func=_cli._cmd_team_removed)
    pt_sync = team_sub.add_parser("sync", help="removed: team memory is gone")
    pt_sync.add_argument("--project", help="accepted and ignored")
    pt_sync.add_argument("--apply-forget", action="store_true",
                         dest="apply_forget", help="accepted and ignored")
    pt_sync.set_defaults(func=_cli._cmd_team_removed)
    pt_status = team_sub.add_parser("status", help="removed: team memory is gone")
    pt_status.add_argument("--json", action="store_true",
                           help="accepted and ignored")
    pt_status.set_defaults(func=_cli._cmd_team_removed)
