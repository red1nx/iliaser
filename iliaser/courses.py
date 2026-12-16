"""Was geladen wird, bestimmt das Dashboard: Kategorien und Einträge wie dort angezeigt."""
from __future__ import annotations

from .parser import CourseEntry, parse_dashboard, parse_membership_overview

DASHBOARD = "ilias.php?baseClass=ilDashboardGUI&cmd=jumpToSelectedItems"
MEMBERSHIP_OVERVIEW = "ilias.php?baseClass=ilmembershipoverviewgui"


def fetch_dashboard(il) -> list[CourseEntry]:
    _, html = il.get_html(DASHBOARD)
    return parse_dashboard(html, il.base)


def fetch_memberships(il) -> list[CourseEntry]:
    _, html = il.get_html(MEMBERSHIP_OVERVIEW)
    return parse_membership_overview(html, il.base)


def by_group(entries: list[CourseEntry]) -> dict[str, list[CourseEntry]]:
    groups: dict[str, list[CourseEntry]] = {}
    for e in entries:
        groups.setdefault(e.group, []).append(e)
    return groups
