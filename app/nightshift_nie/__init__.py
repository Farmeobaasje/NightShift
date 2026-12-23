"""NightShift Intelligence Engine (NIE): libraries the existing worker may call.

Design rules (docs/nie/inventory/architecture.md, approved 2026-12-16):
- No process, queue, run status or scheduler of its own: the Worker and Control stay the only owners.
- Everything is OFF unless cfg['intelligence']['nie'] switches it on; with flags off nothing here is called.
- Advice and evidence only: existing rights (safe_path, POLICY, acceptance lock, Docker network) and QA decide.
- Python standard library only.
"""
SCHEMA_VERSION = 1
