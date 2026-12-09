"""Shared constants. Folder and file rules come from pipeline_core (shared with the Blender add-ons)."""


APP_NAME = "GM's Screen"
APP_ID = "GMScreen"
APP_VERSION = "1.4.1"

from .pipeline_core import *  # noqa: F401,F403  (layout, categories, statuses, naming)

# App data inside the project (checked in to version control, merge friendly)
GMS_DIR = ".gmscreen"
GMS_PROJECT = "project.json"
GMS_USERS = "users.json"
GMS_ISSUES = "issues"
GMS_NOTES = "notes"
GMS_ACTIVITY = "activity"

# Dev tracker (Jira / Linear conventions)
ISSUE_TYPES = [("bug", "Bug", "#ef4444"), ("feature", "Feature", "#8b5cf6"),
               ("task", "Task", "#3b82f6"), ("chore", "Chore", "#6b7280")]
ISSUE_STATUSES = [("backlog", "Backlog", "#52525b"), ("todo", "Todo", "#a1a1aa"),
                  ("in_progress", "In Progress", "#3b82f6"), ("in_review", "In Review", "#f59e0b"),
                  ("done", "Done", "#22c55e"), ("canceled", "Canceled", "#3f3f46")]
ISSUE_PRIORITIES = [("urgent", "Urgent", "#ef4444"), ("high", "High", "#f97316"),
                    ("medium", "Medium", "#eab308"), ("low", "Low", "#3b82f6"),
                    ("none", "No priority", "#6b7280")]
ISSUE_TYPE_LABEL = {k: v for k, v, _ in ISSUE_TYPES}
ISSUE_STATUS_LABEL = {k: v for k, v, _ in ISSUE_STATUSES}
ISSUE_PRIORITY_LABEL = {k: v for k, v, _ in ISSUE_PRIORITIES}
ISSUE_COLORS = {k: c for k, _, c in ISSUE_TYPES + ISSUE_STATUSES + ISSUE_PRIORITIES}

