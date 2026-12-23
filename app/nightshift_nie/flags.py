"""F01 — feature flags under cfg['intelligence']['nie'] (the existing cfg['intelligence'] keeps its own keys).

Defaults are all OFF and network is never allowed. Unknown flag names are ignored and reported, like the bootstrap parser
ignores fields it does not know; a non-boolean value is an error (a typo must not switch something on).
"""
from __future__ import annotations

FLAGS = {
    'telemetry': False,      # F03: mirror worker events into the NIE store (sanitized)
    'store': False,          # F02: project-scoped storage
    'context': False,        # C*: context compiler advice
    'memory': False,         # M*: memory advice
    'routing': False,        # N*: routing advice (never decides)
}
FIXED = {'network': False}   # not configurable in V1


class Flags:
    def __init__(self, values, unknown=()):
        self._v = dict(values); self.unknown = tuple(unknown)
    def __getattr__(self, name):
        if name.startswith('_') or name == 'unknown': raise AttributeError(name)
        if name in self._v: return self._v[name]
        if name in FIXED: return FIXED[name]
        raise AttributeError(name)
    @property
    def any(self):
        return any(self._v.values())
    def as_dict(self):
        return dict(self._v, **FIXED)


def parse(cfg):
    """Flags from a run config. Legacy configs without any intelligence keys get all defaults (F01-AC01)."""
    intel = (cfg or {}).get('intelligence') if isinstance(cfg, dict) else None
    raw = (intel or {}).get('nie') if isinstance(intel, dict) else None
    if raw is None: return Flags(FLAGS)
    if raw is True or raw is False: return Flags({k: bool(raw) for k in FLAGS})
    if not isinstance(raw, dict): raise ValueError("intelligence.nie must be an object or true/false")
    values = dict(FLAGS); unknown = []
    for k, v in raw.items():
        if k in FIXED:
            if v: raise ValueError(f'intelligence.nie.{k} cannot be enabled in V1')
            continue
        if k not in FLAGS: unknown.append(k); continue
        if not isinstance(v, bool): raise ValueError(f'intelligence.nie.{k} must be true or false')
        values[k] = v
    if values['telemetry'] or values['context'] or values['memory']: values['store'] = True  # telemetry, Cortex and memory need the store
    return Flags(values, unknown)
