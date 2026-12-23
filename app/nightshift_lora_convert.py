"""PEFT LoRA (.safetensors) -> llama.cpp LoRA (.gguf) for the local base model, in plain Python (no numpy, no external scripts).

Every step is checked and reported; anything that cannot be converted faithfully stops the conversion with the reason.
Only modules that map onto an existing tensor of the base model with matching shapes are accepted; a partial adapter is never written.
"""
from __future__ import annotations
import hashlib, json, math, re, struct
from pathlib import Path

ALIGN = 32
F32, F16 = 0, 1
DT = {'F32': ('f', 4), 'F16': ('e', 2), 'BF16': (None, 2)}
# PEFT module path (after "layers.N.") -> tensor name in the GGUF base model (llama.cpp naming)
MODULES = [
    (r'self_attn\.q_proj(?:\.linear)?', 'attn_q'),
    (r'self_attn\.k_proj(?:\.linear)?', 'attn_k'),
    (r'self_attn\.v_proj(?:\.linear)?', 'attn_v'),
    (r'self_attn\.o_proj(?:\.linear)?', 'attn_output'),
    (r'self_attn\.o_proj\.gate_proj', 'attn_gate'),
    (r'self_attn\.relative_position_bias(?:\.linear)?', 'attn_rel'),  # relative attention projection (2304 -> 384); shape-checked against the base
    # The same six matrices under the names of the original Inkling 2 checkpoint (adapters trained with Tinker). llama.cpp's own
    # gguf-py/tensor_mapping.py maps these names one to one, and conversion/inkling2.py copies them without permuting or transposing.
    (r'attn\.wq_du', 'attn_q'), (r'attn\.wk_dv', 'attn_k'), (r'attn\.wv_dv', 'attn_v'), (r'attn\.wo_ud', 'attn_output'), (r'attn\.gate_attn', 'attn_gate'), (r'attn\.wr_du', 'attn_rel'),
]
KEY = re.compile(r'^(?P<pre>.*?)layers\.(?P<n>\d+)\.(?P<mod>.+)\.lora_(?P<ab>[AB])(?:\.default)?\.weight$')


class ConvertError(Exception):
    pass


# ---------- reading ----------
def read_safetensors_header(path):
    with open(path, 'rb') as f:
        raw = f.read(8)
        if len(raw) != 8: raise ConvertError('Bestand is te kort voor safetensors')
        n, = struct.unpack('<Q', raw)
        if not 2 <= n <= 64 * 1024 * 1024: raise ConvertError(f'Onwaarschijnlijke headergrootte ({n} bytes): geen geldig safetensors-bestand')
        head = json.loads(f.read(n))
    meta = head.pop('__metadata__', None) or {}
    return head, 8 + n, meta


def read_gguf_info(path):
    """{'kv': {...}, 'tensors': {name: (ne tuple, type)}} without reading tensor data."""
    with open(path, 'rb') as f:
        if f.read(4) != b'GGUF': raise ConvertError(f'{Path(path).name} is geen GGUF-bestand')
        ver, nt, nkv = struct.unpack('<IQQ', f.read(20))
        def s():
            n, = struct.unpack('<Q', f.read(8)); return f.read(n).decode('utf-8', 'replace')
        sz = {0: 'B', 1: 'b', 2: 'H', 3: 'h', 4: 'I', 5: 'i', 6: 'f', 7: '?', 10: 'Q', 11: 'q', 12: 'd'}
        def val(t):
            if t == 8: return s()
            if t == 9:
                at, n = struct.unpack('<IQ', f.read(12))
                if at == 8: return [s() for _ in range(n)]
                if at == 9: raise ConvertError('Geneste arrays in GGUF niet ondersteund')
                fmt = sz[at]; data = f.read(struct.calcsize(fmt) * n)
                return list(struct.unpack('<' + fmt * n, data)) if n <= 4096 else f'<{n} items>'
            fmt = sz[t]; return struct.unpack('<' + fmt, f.read(struct.calcsize(fmt)))[0]
        kv = {}
        for _ in range(nkv):
            k = s(); t, = struct.unpack('<I', f.read(4)); kv[k] = val(t)
        tensors = {}
        for _ in range(nt):
            name = s(); nd, = struct.unpack('<I', f.read(4)); ne = struct.unpack('<' + 'Q' * nd, f.read(8 * nd)); t, _off = struct.unpack('<IQ', f.read(12))
            tensors[name] = (tuple(ne), t)
    return {'version': ver, 'kv': kv, 'tensors': tensors}


def tensor_values(f, start, info):
    """Raw tensor -> tuple of Python floats (F32/F16/BF16)."""
    dtype = info['dtype']; a, b = info['data_offsets']
    f.seek(start + a); raw = f.read(b - a)
    if len(raw) != b - a: raise ConvertError('Tensordata afgekapt: bestand is onvolledig')
    if dtype == 'F32': return struct.unpack(f'<{len(raw) // 4}f', raw)
    if dtype == 'F16': return struct.unpack(f'<{len(raw) // 2}e', raw)
    if dtype == 'BF16':  # bf16 = upper half of f32: put the two bytes in the high half of each 4-byte word
        out = bytearray(len(raw) * 2); out[2::4] = raw[0::2]; out[3::4] = raw[1::2]
        return struct.unpack(f'<{len(raw) // 2}f', bytes(out))
    raise ConvertError(f'Datatype {dtype} niet ondersteund')


# ---------- planning ----------
def parse_header(raw):
    """Safetensors header bytes (8-byte length + JSON, as fetched with a range request) -> (head, data start)."""
    if len(raw) < 8: raise ConvertError('Header te kort')
    n, = struct.unpack('<Q', raw[:8])
    if len(raw) < 8 + n: raise ConvertError('Header onvolledig')
    head = json.loads(raw[8:8 + n]); head.pop('__metadata__', None); return head, 8 + n


def plan(adapter_path, config, base_info, header=None):
    """Check everything that can be checked before writing; returns (plan dict, report lines). Raises ConvertError on any blocker.
    header=(head, start) checks a remote file from its header alone, before downloading it."""
    lines = []; say = lines.append
    head, start = header if header else read_safetensors_header(adapter_path)[:2]
    dtypes = sorted({v.get('dtype') for v in head.values()})
    say(f'1. Adapterbestand: {Path(adapter_path).name} — {len(head)} tensors, datatype(s) {", ".join(dtypes)}, header {start} bytes.')
    bad = [d for d in dtypes if d not in DT]
    if bad: raise ConvertError(f'Datatype(s) {bad} niet ondersteund (alleen F32, F16, BF16).')

    if not isinstance(config, dict): raise ConvertError('adapter_config.json ontbreekt: zonder r en lora_alpha is de sterkte van de adapter onbekend.')
    peft_type = str(config.get('peft_type') or 'LORA').upper(); r = config.get('r'); alpha = config.get('lora_alpha')
    say(f'2. Instellingen (adapter_config.json): type {peft_type}, r={r}, lora_alpha={alpha}, rslora={bool(config.get("use_rslora"))}, '
        f'dora={bool(config.get("use_dora"))}, basismodel {config.get("base_model_name_or_path") or "(niet vermeld)"}.')
    if peft_type != 'LORA': raise ConvertError(f'PEFT-type {peft_type} is geen gewone LoRA.')
    if config.get('use_dora'): raise ConvertError('DoRA-adapters kan llama.cpp niet laden als LoRA.')
    if config.get('rank_pattern') or config.get('alpha_pattern'): raise ConvertError('Per-laag afwijkende r/alpha (rank_pattern/alpha_pattern) wordt niet ondersteund.')
    if config.get('modules_to_save'): raise ConvertError(f'Adapter vervangt ook volledige modules ({config["modules_to_save"]}); dat is meer dan een LoRA.')
    try: r = int(r); alpha = float(alpha)
    except (TypeError, ValueError): raise ConvertError('r of lora_alpha ontbreekt of is geen getal.')
    eff_alpha = alpha * math.sqrt(r) if config.get('use_rslora') else alpha  # llama.cpp scales by alpha/r; rsLoRA wants alpha/sqrt(r)
    say(f'   Schaal in llama.cpp: alpha/r = {eff_alpha:g}/{r} = {eff_alpha / r:.4g}' + (' (rsLoRA omgerekend)' if config.get('use_rslora') else '') + '.')

    arch = base_info['kv'].get('general.architecture'); blocks = base_info['kv'].get(f'{arch}.block_count')
    say(f'3. Basismodel: architectuur {arch}, {blocks} lagen, {len(base_info["tensors"])} tensors.')

    pairs = {}; unknown = []
    for key, info in head.items():
        m = KEY.match(key)
        if not m: unknown.append(key); continue
        if re.search(r'vision|visual|mm_projector|audio', m['pre']): unknown.append(key); continue
        target = next((t for pat, t in MODULES if re.fullmatch(pat, m['mod'])), None)
        if not target: unknown.append(key); continue
        name = f'blk.{int(m["n"])}.{target}.weight'
        pairs.setdefault(name, {})[m['ab']] = (key, info)
    if unknown:
        kinds = {}
        for k in unknown:
            kind = ('experts (MoE): llama.cpp kan geen LoRA op de samengevoegde experts laden' if re.search(r'expert', k) else
                    'uitvoerlaag (lm_head/output)' if re.search(r'lm_head|\boutput\b|embed', k) else
                    'vision/audio' if re.search(r'vision|visual|mm_projector|audio', k) else 'onbekende namen (niet te koppelen aan het basismodel)')
            kinds.setdefault(kind, set()).add(re.sub(r'\.lora_[AB].*$', '', re.sub(r'\d+', 'N', k)))
        parts = [f'{kind}: ' + ', '.join(sorted(v)[:4]) + (' …' if len(v) > 4 else '') for kind, v in sorted(kinds.items())]
        raise ConvertError(f'{len(unknown)} van {len(head)} tensors kunnen niet als LoRA op dit basismodel — ' + ' | '.join(parts) +
                           '. Een gedeeltelijke omzetting zou de adapter veranderen, dus er is niets geschreven.')

    rows = []; total = 0
    for name in sorted(pairs, key=lambda n: (int(n.split('.')[1]), n)):
        p = pairs[name]
        if set(p) != {'A', 'B'}: raise ConvertError(f'{name}: lora_A of lora_B ontbreekt.')
        (ka, ia), (kb, ib) = p['A'], p['B']
        sa, sb = ia['shape'], ib['shape']
        if name not in base_info['tensors']: raise ConvertError(f'{name} bestaat niet in het basismodel (bron {ka}).')
        ne = base_info['tensors'][name][0]
        if len(sa) != 2 or len(sb) != 2: raise ConvertError(f'{name}: verwachte 2D-matrices, kreeg {sa} en {sb}.')
        if sa[0] != r or sb[1] != r: raise ConvertError(f'{name}: rang {sa[0]}/{sb[1]} past niet bij r={r}.')
        if (sa[1], sb[0]) != (ne[0], ne[1]): raise ConvertError(f'{name}: vorm in→uit {sa[1]}→{sb[0]} past niet bij het basismodel {ne[0]}→{ne[1]}.')
        rows.append({'target': name, 'a': ka, 'b': kb, 'shape_a': sa, 'shape_b': sb, 'dtype': ia['dtype']}); total += sa[0] * sa[1] + sb[0] * sb[1]
    if not rows: raise ConvertError('Geen enkele LoRA-tensor gevonden.')
    kinds = sorted({row['target'].split('.')[2] for row in rows}); layers = sorted({int(row['target'].split('.')[1]) for row in rows})
    say(f'4. Koppeling: {len(rows)} matrixparen → {", ".join(kinds)} in lagen {layers[0]}–{layers[-1]} ({len(layers)} lagen). '
        f'Alle vormen kloppen met het basismodel. Voorbeeld: {rows[0]["a"].rsplit(".lora_", 1)[0]} → {rows[0]["target"]}.')
    return {'rows': rows, 'start': start, 'head': head, 'arch': arch, 'alpha': eff_alpha, 'r': r, 'params': total}, lines


# ---------- writing ----------
def _str(b, s):
    s = s.encode('utf-8'); b += struct.pack('<Q', len(s)) + s


def write_gguf(out, arch, alpha, name, tensors):
    """tensors: list of (name, ne tuple, bytes F16). Writes a GGUF v3 adapter file."""
    head = bytearray(b'GGUF') + struct.pack('<IQQ', 3, len(tensors), 5)
    for k, t, v in (('general.architecture', 8, arch), ('general.type', 8, 'adapter'), ('adapter.type', 8, 'lora'),
                    ('general.name', 8, name), ('adapter.lora.alpha', 6, float(alpha))):
        _str(head, k); head += struct.pack('<I', t)
        if t == 8: _str(head, v)
        else: head += struct.pack('<f', v)
    offset = 0; offsets = []
    for tname, ne, data in tensors:
        offsets.append(offset); offset += len(data); offset += (-offset) % ALIGN
    for (tname, ne, data), off in zip(tensors, offsets):
        _str(head, tname); head += struct.pack('<I', len(ne)) + struct.pack('<' + 'Q' * len(ne), *ne) + struct.pack('<IQ', F16, off)
    head += b'\0' * ((-len(head)) % ALIGN)
    tmp = Path(str(out) + '.part')
    with open(tmp, 'wb') as f:
        f.write(head)
        for tname, ne, data in tensors:
            f.write(data); f.write(b'\0' * ((-len(data)) % ALIGN))
    tmp.replace(out)


def convert(adapter_path, config, base_model, out, name='Adapter', progress=lambda line: None):
    """Full conversion with report. Returns dict(report=[...], out=path, sha256=..., size=...). Raises ConvertError with the report so far."""
    report = []
    def say(x): report.append(x); progress(x)
    try:
        base = read_gguf_info(base_model)
        p, lines = plan(adapter_path, config, base)
        for x in lines: say(x)
        tensors = []; overflow = 0; nonfinite = 0; biggest = 0.0
        with open(adapter_path, 'rb') as f:
            for i, row in enumerate(p['rows']):
                for key, part in ((row['a'], 'lora_a'), (row['b'], 'lora_b')):
                    info = p['head'][key]; vals = tensor_values(f, p['start'], info)
                    if not all(map(math.isfinite, vals)): nonfinite += 1; continue
                    big = max(map(abs, vals)) if vals else 0.0; biggest = max(biggest, big)
                    if big > 65504: overflow += 1; continue
                    shape = info['shape']; ne = (shape[1], shape[0])  # ggml order: fastest dimension first
                    tensors.append((row['target'] + '.' + part, ne, struct.pack(f'<{len(vals)}e', *vals)))
                if i % 24 == 23: progress(f'   … {i + 1}/{len(p["rows"])} paren omgezet')
        if nonfinite: raise ConvertError(f'{nonfinite} tensor(s) bevatten NaN/oneindig: de adapter is beschadigd.')
        if overflow: raise ConvertError(f'{overflow} tensor(s) hebben waarden boven het F16-bereik (max {biggest:.3g}).')
        say(f'5. Gegevens: {p["params"]:,} getallen naar F16 omgezet; alles eindig, grootste waarde {biggest:.4g} (F16-bereik ±65504).')
        out = Path(out); out.parent.mkdir(parents=True, exist_ok=True)
        write_gguf(out, p['arch'], p['alpha'], name, tensors)
        check = read_gguf_info(out)
        ok = (check['kv'].get('general.type') == 'adapter' and check['kv'].get('adapter.type') == 'lora' and len(check['tensors']) == len(tensors)
              and all(check['tensors'][n][0] == ne for n, ne, _ in tensors))
        if not ok: out.unlink(missing_ok=True); raise ConvertError('Teruglezen van het geschreven bestand klopte niet; bestand verwijderd.')
        digest = hashlib.sha256(out.read_bytes()).hexdigest(); size = out.stat().st_size
        say(f'6. Geschreven en teruggelezen: {out.name}, {size / 1024 ** 2:.1f} MiB, {len(tensors)} tensors, alpha {p["alpha"]:g}, SHA-256 {digest[:16]}….')
        return {'report': report, 'out': str(out), 'sha256': digest, 'size': size, 'tensors': len(tensors), 'alpha': p['alpha'], 'r': p['r'],
                'targets': sorted({t[0].split('.')[2] for t in tensors})}
    except ConvertError as e:
        say('✗ Gestopt: ' + str(e)); e.report = report; raise
