"""F01 — permission adapter that can only narrow existing rights, never widen them.

The worker's real rights stay where they are (safe_path, POLICY, acceptance lock, Docker network, cfg['allow']).
`narrow(base, request)` returns the intersection; unknown or missing rights are denied.
"""
from __future__ import annotations

RIGHTS = ('commands', 'network', 'packages', 'fetch', 'write', 'external_helpers')


def narrow(base, request=None):
    """base: the rights the run already has (bool per name). request: what NIE asks for (bool per name), or None to just
    mirror base. A right is True only if base grants it (exactly True) and, when a request is given, the request asks for
    it too. Rights NIE requests for itself never include network in V1."""
    base = base if isinstance(base, dict) else {}
    request = request if isinstance(request, dict) else None
    out = {}
    for r in RIGHTS:
        granted = base.get(r) is True
        if request is not None: granted = granted and request.get(r) is True and r != 'network'
        out[r] = granted
    return out


def is_narrower_or_equal(base, result):
    return all(not result.get(r) or base.get(r) is True for r in RIGHTS)
