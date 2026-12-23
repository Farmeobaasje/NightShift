"""N02 — hardware- and budget-aware selection (preflight, lease, hysteresis).

Measurements come from the existing helpers (`nightshift_perf.gpu_info`, `nightshift_models._ram`,
`nightshift_perf.kv_bytes_per_token`) or are passed in; every number is labelled observed / estimated / unknown.

Rules:
* Preflight: weights + KV cache (context x bytes/token) + runtime overhead + headroom must fit the explicit budget
  (a fraction of VRAM, never more than the legacy limits); otherwise the profile is refused (N02-AC01).
* Unknown hardware: only a conservative budget (configurable, default 0 = block) is used (N02-AC02).
* Exclusive GPU lease: NIE never holds two large models at once unless the config says the provider supports it (N02-AC03).
* Switching only at a workorder boundary, after a minimum dwell time, and only for a clear gain (hysteresis). Measured
  load time is recorded as switch cost when the provider reports it, else 'unknown' (N02-AC04).
* An OOM marks that model+context as infeasible and suggests a smaller context; nothing is killed, no process is touched,
  and the legacy num_ctx/model limits stay the upper bound (N02-AC05).
"""
from __future__ import annotations

import time

GIB = 1024 ** 3
DEFAULT_BUDGET = {'vram_fraction': 0.90, 'headroom_bytes': 512 * 1024 ** 2, 'runtime_bytes': 600 * 1024 ** 2,
                  'unknown_hw_budget_bytes': 0, 'large_model_bytes': 4 * GIB, 'concurrent_large_models': False,
                  'min_dwell_s': 600, 'min_gain': 0.15}
CONSERVATIVE_KV_BYTES_PER_TOKEN = 160 * 1024     # labelled estimate when the architecture is unknown


def measure(gpu_info=None, ram=None):
    """{'vram','vram_free','ram','source'} from the existing helpers; never raises."""
    try:
        if gpu_info is None:
            import nightshift_perf as perf
            gpu_info = perf.gpu_info()
    except Exception:
        gpu_info = {}
    try:
        if ram is None:
            import nightshift_models as nsm
            ram = nsm._ram()
    except Exception:
        ram = None
    if not gpu_info or not gpu_info.get('total'):
        return {'vram': None, 'vram_free': None, 'ram': ram, 'gpu': None, 'source': 'unknown'}
    return {'vram': gpu_info['total'], 'vram_free': gpu_info.get('free'), 'ram': ram, 'gpu': gpu_info.get('name'), 'source': 'observed'}


class Planner:
    def __init__(self, hw, budget=None, legacy=None, clock=time.monotonic):
        self.hw = dict(hw); self.b = dict(DEFAULT_BUDGET, **(budget or {})); self.legacy = dict(legacy or {})
        self.clock = clock; self.lease = None; self.switches = []; self.infeasible = set(); self.last_switch = None

    def limit(self):
        """Usable bytes for one model: an explicit budget, or the conservative unknown-hardware budget."""
        if self.hw.get('source') != 'observed' or not self.hw.get('vram'):
            return int(self.b['unknown_hw_budget_bytes']), 'unknown hardware: conservative budget'
        return int(self.hw['vram'] * self.b['vram_fraction']) - int(self.b['headroom_bytes']), 'observed VRAM x fraction - headroom'

    def need(self, size_bytes, context, kv_bytes_per_token=None):
        kv = kv_bytes_per_token if kv_bytes_per_token else CONSERVATIVE_KV_BYTES_PER_TOKEN
        return {'weights': int(size_bytes), 'kv': int(context) * int(kv), 'runtime': int(self.b['runtime_bytes']),
                'total': int(size_bytes) + int(context) * int(kv) + int(self.b['runtime_bytes']),
                'kv_source': 'estimated' if kv_bytes_per_token else 'estimated-conservative'}

    def preflight(self, model_config_id, size_bytes, context, kv_bytes_per_token=None):
        """{'ok', 'reason', 'need', 'limit', 'context'}; context never above the legacy num_ctx."""
        cap = self.legacy.get('num_ctx')
        if cap and context > cap: context = cap
        need = self.need(size_bytes, context, kv_bytes_per_token); limit, why = self.limit()
        if (model_config_id, context) in self.infeasible:
            return {'ok': False, 'reason': 'OOM seen before for this model and context', 'need': need, 'limit': limit, 'context': context}
        if limit <= 0: return {'ok': False, 'reason': f'BLOCKED: {why}, no budget to load', 'need': need, 'limit': limit, 'context': context}
        if need['total'] > limit:
            return {'ok': False, 'reason': f'needs {need["total"] // 2**20} MiB > budget {limit // 2**20} MiB ({why})', 'need': need, 'limit': limit, 'context': context}
        return {'ok': True, 'reason': why, 'need': need, 'limit': limit, 'context': context}

    def largest_context(self, model_config_id, size_bytes, kv_bytes_per_token=None, start=None):
        ctx = int(start or self.legacy.get('num_ctx') or 32768)
        while ctx >= 2048:
            if self.preflight(model_config_id, size_bytes, ctx, kv_bytes_per_token)['ok']: return ctx
            ctx //= 2
        return None

    # ---- lease ----
    def acquire(self, model_config_id, size_bytes):
        large = size_bytes >= self.b['large_model_bytes']
        if self.lease and self.lease['model'] != model_config_id and (large or self.lease['large']) and not self.b['concurrent_large_models']:
            return {'ok': False, 'reason': f'GPU lease held by {self.lease["model"]}; release at a workorder boundary first'}
        self.lease = {'model': model_config_id, 'large': large, 'since': self.clock()}
        return {'ok': True}

    def release(self, model_config_id):
        if self.lease and self.lease['model'] == model_config_id: self.lease = None; return True
        return False

    # ---- hysteresis ----
    def should_switch(self, current, candidate, at_boundary, gain):
        if candidate == current: return False, 'same model'
        if not at_boundary: return False, 'only at a workorder boundary'
        if self.last_switch is not None and self.clock() - self.last_switch < self.b['min_dwell_s']:
            return False, f'minimum dwell {self.b["min_dwell_s"]} s not reached'
        if gain < self.b['min_gain']: return False, f'gain {gain:.2f} below {self.b["min_gain"]}'
        return True, 'switch allowed'

    def record_switch(self, frm, to, load_seconds=None, ok=True, error=None):
        self.last_switch = self.clock()
        rec = {'from': frm, 'to': to, 'load_seconds': load_seconds, 'cost_source': 'observed' if load_seconds is not None else 'unknown',
               'ok': ok, 'error': (str(error)[:160] if error else None)}
        self.switches.append(rec); return rec

    # ---- OOM ----
    def on_oom(self, model_config_id, context, size_bytes, kv_bytes_per_token=None):
        """Mark infeasible, release the lease, suggest a smaller context. Kills nothing."""
        self.infeasible.add((model_config_id, context)); self.release(model_config_id)
        smaller = None; ctx = context // 2
        while ctx >= 2048:
            if self.preflight(model_config_id, size_bytes, ctx, kv_bytes_per_token)['ok']: smaller = ctx; break
            ctx //= 2
        return {'action': 'retry_smaller_context' if smaller else 'BLOCKED', 'context': smaller, 'killed_processes': 0}
