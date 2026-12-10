# -*- coding: utf-8 -*-
"""The data-path map (docs/data-paths.md + docs/data_paths.json) stays true.

The map says which function behind which page or API reads which table, and
which function of which brand feed writes it. Nothing here runs the app and
nothing touches the network: the source files are parsed with ``ast`` only.

* every function named in the map exists, and its own code (docstring and
  nested functions left out) really names each table the map gives for it;
* every route exists with that path on exactly that function;
* a table marked ``legacy`` is read by no function of any current view;
* every function that touches ``vehicle_trips`` is in the map (a new reader
  or writer has to be added, which is the point);
* the Markdown page names every table, path and function of the JSON.
"""
import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAP = json.loads((ROOT / 'docs' / 'data_paths.json').read_text(encoding='utf-8'))
DOC = (ROOT / 'docs' / 'data-paths.md').read_text(encoding='utf-8')

_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
_cache = {}


def _tree(rel):
    if rel not in _cache:
        _cache[rel] = ast.parse((ROOT / rel).read_text(encoding='utf-8'))
    return _cache[rel]


def _source_files():
    out = ['app.py']
    for p in sorted((ROOT / 'services').rglob('*.py')):
        out.append(p.relative_to(ROOT).as_posix())
    return out


def _functions(rel):
    """All functions of a file, nested ones included, name -> [nodes]."""
    found = {}
    for node in ast.walk(_tree(rel)):
        if isinstance(node, _FUNCS):
            found.setdefault(node.name, []).append(node)
    return found


def _own_text(fn):
    """Names and string constants of the function's own code: no docstring,
    no nested function (those are their own entries)."""
    parts = []
    body = list(fn.body)
    if (body and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)):
        body = body[1:]
    stack = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, _FUNCS + (ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, ast.Name):
            parts.append(node.id)
        elif isinstance(node, ast.Attribute):
            parts.append(node.attr)
        elif isinstance(node, ast.alias):
            parts.append(node.name)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            parts.append(node.value)
        stack.extend(ast.iter_child_nodes(node))
    return ' '.join(parts)


def _names(table, spec):
    return re.compile(r'\b(?:%s|%s)\b' % (re.escape(spec['model']), re.escape(table)))


def _resolve(ref):
    rel, _, name = ref.partition(':')
    nodes = _functions(rel).get(name)
    assert nodes, f'{ref}: function not found'
    return nodes


def _all_refs():
    for view in MAP['views']:
        for r in view['reads']:
            yield r
    for src in MAP['sources']:
        for w in src['writes']:
            yield w


def _check_mentions(ref, tables):
    nodes = _resolve(ref)
    text = ' '.join(_own_text(n) for n in nodes)
    for table in tables:
        spec = MAP['tables'][table]
        assert _names(table, spec).search(text), \
            f'{ref} is listed for {table}, but its code never names it'


def test_map_shape():
    assert MAP['schema'] == 1
    for name, spec in MAP['tables'].items():
        assert spec['role'] in ('primary', 'secondary', 'legacy'), name
        assert spec['model'] and spec['note'], name
    for view in MAP['views']:
        assert view['path'].startswith('/') and view['route'] and view['reads'], view
    for src in MAP['sources']:
        assert src['brand'] and src['writes'], src


def test_every_listed_function_exists_and_names_its_tables():
    for ref in _all_refs():
        for table in ref['tables']:
            assert table in MAP['tables'], f"{ref['fn']}: unknown table {table}"
        _check_mentions(ref['fn'], ref['tables'])


def test_every_view_is_a_real_route():
    for view in MAP['views']:
        nodes = _resolve(view['route'])
        paths = set()
        for node in nodes:
            for dec in node.decorator_list:
                if (isinstance(dec, ast.Call) and dec.args
                        and isinstance(dec.args[0], ast.Constant)):
                    paths.add(dec.args[0].value)
        assert view['path'] in paths, \
            f"{view['route']} is not routed at {view['path']} (has {sorted(paths)})"


def test_legacy_tables_are_not_read_by_any_current_view():
    legacy = {t for t, s in MAP['tables'].items() if s['role'] == 'legacy'}
    for view in MAP['views']:
        for r in view['reads']:
            clash = legacy & set(r['tables'])
            assert not clash, \
                f"{view['path']} reads legacy table(s) {sorted(clash)} via {r['fn']}"


def test_legacy_rule_catches_a_violation():
    """The rule above has teeth: a view reading a legacy table is caught."""
    fake = {'tables': {'t': {'role': 'legacy'}},
            'views': [{'path': '/x', 'reads': [{'fn': 'a.py:f', 'tables': ['t']}]}]}
    legacy = {t for t, s in fake['tables'].items() if s['role'] == 'legacy'}
    hits = [v for v in fake['views'] for r in v['reads'] if legacy & set(r['tables'])]
    assert hits


def test_vehicle_trips_is_a_secondary_feed_not_dead():
    """Guards the finding behind this map: the Fahrtenbuch is built from
    parking events; vehicle_trips is the manufacturer-reported second feed
    that is still read (km basis of the report, trip detail, the capability
    probe) and written by four sources."""
    assert MAP['tables']['parking_events']['role'] == 'primary'
    assert MAP['tables']['vehicle_trips']['role'] == 'secondary'
    readers = [r for v in MAP['views'] for r in v['reads']
               if 'vehicle_trips' in r['tables']]
    writers = [w for s in MAP['sources'] for w in s['writes']
               if 'vehicle_trips' in w['tables']]
    assert readers and len(writers) >= 4


def test_every_vehicle_trips_toucher_is_in_the_map():
    known = {r['fn'] for r in _all_refs() if 'vehicle_trips' in r['tables']}
    known |= set(MAP['vehicle_trips_other'])
    spec = MAP['tables']['vehicle_trips']
    pat = _names('vehicle_trips', spec)
    missing = []
    for rel in _source_files():
        for name, nodes in _functions(rel).items():
            if any(pat.search(_own_text(n)) for n in nodes) and f'{rel}:{name}' not in known:
                missing.append(f'{rel}:{name}')
    assert not missing, ('functions touch vehicle_trips but are not in '
                         'docs/data_paths.json: ' + ', '.join(sorted(missing)))


def test_other_entries_still_touch_the_table():
    pat = _names('vehicle_trips', MAP['tables']['vehicle_trips'])
    for ref in MAP['vehicle_trips_other']:
        text = ' '.join(_own_text(n) for n in _resolve(ref))
        assert pat.search(text), f'{ref} no longer touches vehicle_trips, drop it'


def test_markdown_names_everything_in_the_json():
    for table in MAP['tables']:
        assert f'`{table}`' in DOC, f'table {table} missing from docs/data-paths.md'
    for view in MAP['views']:
        assert f"`{view['path']}`" in DOC, f"{view['path']} missing from the page"
    for ref in _all_refs():
        assert f"`{ref['fn']}`" in DOC, f"{ref['fn']} missing from the page"
    for ref in MAP['vehicle_trips_other']:
        assert f'`{ref}`' in DOC, f'{ref} missing from the page'
    assert '## Legacy tables' in DOC
