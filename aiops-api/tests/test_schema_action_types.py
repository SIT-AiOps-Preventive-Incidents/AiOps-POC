"""Every fix the agent can propose must be storable: the remediation_candidates CHECK constraint lists the allowed
action types. start_container was added to remediation.ACTIONS without it, and every analysis that proposed it failed
with "violates check constraint remediation_candidates_action_type_check"."""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import remediation  # noqa: E402

SCHEMA = open(os.path.join(os.path.dirname(__file__), "..", "app", "schema.sql")).read()


def allowed(sql: str) -> set[str]:
    return set(re.findall(r"'([a-z_]+)'", sql))


def test_every_action_the_agent_proposes_is_allowed_by_the_table_and_by_existing_databases():
    # existing databases keep the old CREATE TABLE: the ALTER that re-adds the constraint is what reaches them
    m = re.search(r"ADD CONSTRAINT remediation_candidates_action_type_check CHECK \(action_type IN \(([^)]*)\)\)", SCHEMA)
    assert m, "schema.sql must re-add remediation_candidates_action_type_check so existing databases get new types"
    assert "DROP CONSTRAINT IF EXISTS remediation_candidates_action_type_check" in SCHEMA
    assert set(remediation.ACTIONS) <= allowed(m.group(1))
    create = re.search(r"CREATE TABLE IF NOT EXISTS remediation_candidates \((.*?)\n\);", SCHEMA, re.S).group(1)
    assert set(remediation.ACTIONS) <= allowed(create.split("action_type", 1)[1].split("params", 1)[0])
