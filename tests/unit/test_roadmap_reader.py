"""Canonical guarded source -> complete, attributable roadmap snapshot."""
import hashlib
import json
import subprocess
from pathlib import Path

from mcp_servers.mcp_repo import logic


def card(identity, status="landed", owner="`codex`", extra=""):
    return f'''<details id="{identity.lower()}">
<summary>{identity} — Interface</summary>
- **Owner:** {owner}
- **Status:** {status}
- **Next step:** larry: review
- **Unknown field:** must remain visible
- [ ] Larry: check the card
{extra}
</details>
'''


def test_full_document_after_30000_nested_details_and_code_fences():
    source = card("WS-01", "accepted") + "\n" + "x" * 31000 + "\n" + card("WS-17", extra="<details><summary>Evidence</summary>safe text</details>")
    source += '\n```md\n' + card("WS-99") + '```\n'
    rows, issues = logic._roadmap_cards(source)
    assert [row["id"] for row in rows] == ["WS-17", "WS-01"]
    assert rows[0]["lifecycle"] == "landed"  # not accepted
    assert rows[0]["checklist"][0]["checked"] is False
    assert rows[0]["fields"]["Unknown field"] == "must remain visible"
    assert "safe text" in rows[0]["details"]
    assert issues == []


def test_shared_owner_is_current_owner_not_authorship_and_unknown_lifecycle_stays():
    rows, issues = logic._roadmap_cards(card("WS-01", "done maybe", "`codex` and `claude`", "- **Implemented by:** larry"))
    assert rows[0]["owner"] == "`codex` and `claude`"
    assert rows[0]["lifecycle"] == "unclassified"
    assert rows[0]["status"] == "done maybe"
    assert any("unclassified" in issue for issue in issues)


def test_duplicate_and_malformed_sections_are_reported():
    rows, issues = logic._roadmap_cards(card("WS-01") + card("WS-01") + '<details id="ws-02">oops')
    assert len(rows) == 1
    assert any("duplicate" in issue for issue in issues)
    assert any("WS-02: unclosed" in issue for issue in issues)


def test_guarded_reader_provenance_logs_and_dirty_state(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_REPO_ROOT", str(tmp_path))
    doc = tmp_path / "ROADMAP.md"; doc.write_text(card("WS-17"))
    logs = tmp_path / "docs/roadmap-log"; logs.mkdir(parents=True)
    good = logs / 'entry.md'
    good.write_text('---\ndate: 2026-10-17\nrows: [WS-17]\nprs: []\n---\n# Progress\n')
    (logs / 'invalid.md').write_text('---\ndate: yesterday\nrows: [WS-17]\n---\n')
    subprocess.run(['git','init','-q',str(tmp_path)], check=True)
    subprocess.run(['git','-C',str(tmp_path),'add','.'], check=True)
    subprocess.run(['git','-C',str(tmp_path),'-c','user.name=Test','-c','user.email=test@example.invalid','-c','core.hooksPath=/dev/null','commit','-qm','fixture'], check=True)
    result = logic.repo_read_file('ROADMAP.md')
    snapshot = result['roadmap']
    assert snapshot['provenance']['sha256'] == hashlib.sha256(doc.read_bytes()).hexdigest()
    assert len(snapshot['provenance']['revision']) == 40
    assert snapshot['provenance']['dirty'] is False
    assert snapshot['provenance']['source_kind'] == 'local_checkout'
    assert snapshot['logs'][0]['sha256'] == hashlib.sha256(good.read_bytes()).hexdigest()
    assert snapshot['logs'][0]['rows'] == ['WS-17']
    assert any('invalid.md' in issue for issue in snapshot['issues'])
    doc.write_text(card('WS-17', 'accepted'))
    assert logic._roadmap_snapshot(tmp_path, logic.repo_read_file('ROADMAP.md')['content'])['provenance']['dirty'] is True


def test_guarded_logs_refuse_symlink_and_aggregate_bounds(tmp_path, monkeypatch):
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    (tmp_path / 'ROADMAP.md').write_text(card('WS-01'))
    logs = tmp_path / 'docs/roadmap-log'; logs.mkdir(parents=True)
    secret = tmp_path / '.env'; secret.write_text('not a log')
    (logs / 'misplaced.md').symlink_to(secret)
    snapshot = logic._roadmap_snapshot(tmp_path, logic.repo_read_file('ROADMAP.md')['content'])
    assert snapshot['logs'] == []
    assert any('path refused' in issue for issue in snapshot['issues'])
    monkeypatch.setattr(logic, 'ROADMAP_SNAPSHOT_MAX_BYTES', 10)
    import pytest
    with pytest.raises(logic.RepoPathError, match='no workstreams were silently truncated'):
        logic._roadmap_snapshot(tmp_path, card('WS-01'))
    refused = logic.repo_read_file('ROADMAP.md')
    assert refused['ok'] is False
    assert 'no workstreams were silently truncated' in refused['error']
    assert 'roadmap' not in refused and 'content' not in refused


def test_generic_read_does_not_add_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    (tmp_path / 'plain.md').write_text('hello')
    assert logic.repo_read_file('plain.md') == {'ok':True, 'path':'plain.md', 'bytes':5, 'content':'hello'}


def test_roadmap_limit_is_separate_from_generic_file_limit(tmp_path, monkeypatch):
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    monkeypatch.setattr(logic, 'REPO_READ_MAX_BYTES', 100)
    monkeypatch.setattr(logic, 'ROADMAP_READ_MAX_BYTES', 1000)
    text = card('WS-01', extra='x' * 500)
    (tmp_path / 'ROADMAP.md').write_text(text)
    (tmp_path / 'plain.md').write_text(text)

    result = logic.repo_read_file('ROADMAP.md')
    assert result['ok'] is True
    assert result['content'] == text
    ordinary = logic.repo_read_file('plain.md')
    assert ordinary['ok'] is False
    assert '100 byte limit' in ordinary['error']

    monkeypatch.setattr(logic, 'ROADMAP_READ_MAX_BYTES', 10)
    refused = logic.repo_read_file('ROADMAP.md')
    assert refused['ok'] is False
    assert '10 byte limit' in refused['error']
    assert 'content' not in refused and 'roadmap' not in refused


def _roadmap_text(size):
    head = card('WS-01') + '\n'
    # The card holds a non-ASCII dash; pad by encoded length so bytes == size.
    return head + 'p' * (size - len(head.encode('utf-8')))


def test_default_roadmap_limits():
    assert logic.ROADMAP_READ_MAX_BYTES == 1024 * 1024
    assert logic.REPO_READ_MAX_BYTES == 256_000
    assert logic.ROADMAP_READ_MAX_BYTES <= logic.ROADMAP_SNAPSHOT_MAX_BYTES


def test_default_limit_reads_roadmap_above_former_384_kib_cap(tmp_path, monkeypatch):
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    size = 600 * 1024
    assert 384 * 1024 < size < logic.ROADMAP_READ_MAX_BYTES
    text = _roadmap_text(size)
    (tmp_path / 'ROADMAP.md').write_text(text)
    (tmp_path / 'plain.md').write_text(text)

    result = logic.repo_read_file('ROADMAP.md')
    assert result['ok'] is True
    assert len(text.encode('utf-8')) == size
    assert result['bytes'] == size
    assert result['content'] == text
    assert len(logic.expand_roadmap_snapshot(result['content'], result['roadmap'])['cards']) == 1
    ordinary = logic.repo_read_file('plain.md')
    assert ordinary['ok'] is False
    assert '256000 byte limit' in ordinary['error']


def test_default_limit_refuses_roadmap_above_one_mib(tmp_path, monkeypatch):
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    (tmp_path / 'ROADMAP.md').write_text(_roadmap_text(logic.ROADMAP_READ_MAX_BYTES + 1))
    refused = logic.repo_read_file('ROADMAP.md')
    assert refused['ok'] is False
    assert f'{logic.ROADMAP_READ_MAX_BYTES} byte limit' in refused['error']
    assert 'content' not in refused and 'roadmap' not in refused


def test_roadmap_second_read_enforces_dedicated_limit(tmp_path, monkeypatch):
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    doc = tmp_path / 'ROADMAP.md'
    doc.write_text(card('WS-01'))
    monkeypatch.setattr(logic, 'ROADMAP_READ_MAX_BYTES', doc.stat().st_size)
    original_read_bytes = Path.read_bytes

    def grown_read_bytes(path):
        if path == doc:
            return b'x' * (logic.ROADMAP_READ_MAX_BYTES + 1)
        return original_read_bytes(path)

    monkeypatch.setattr(Path, 'read_bytes', grown_read_bytes)
    refused = logic.repo_read_file('ROADMAP.md')
    assert refused['ok'] is False
    assert 'Roadmap grew beyond the read limit; not truncated' in refused['error']
    assert 'content' not in refused and 'roadmap' not in refused


def test_real_repo_has_complete_card_count_and_bounded_snapshot(monkeypatch):
    import re
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(root))
    result = logic.repo_read_file('ROADMAP.md')
    assert result['ok'], result.get('error')
    expected = re.findall(r'<details id="(ws-\d+)">', result['content'])
    snapshot = logic.expand_roadmap_snapshot(result['content'], logic._roadmap_snapshot(root, result['content']))
    assert {row['id'].lower() for row in snapshot['cards']} == set(expected)
    assert len(snapshot['cards']) == len(expected)
    assert len(json.dumps(snapshot).encode()) < logic.ROADMAP_SNAPSHOT_MAX_BYTES


def test_roadmap_read_adds_only_reserved_snapshot_field(tmp_path, monkeypatch):
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    (tmp_path / 'ROADMAP.md').write_text(card('WS-01'))
    result = logic.repo_read_file('ROADMAP.md')
    assert set(result) == {'ok', 'path', 'bytes', 'content', 'roadmap'}


def test_log_count_and_total_size_refuse_instead_of_partial_snapshot(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    (tmp_path / 'ROADMAP.md').write_text(card('WS-17'))
    logs = tmp_path / 'docs/roadmap-log'; logs.mkdir(parents=True)
    for index in range(3):
        (logs / f'{index}.md').write_text('---\ndate: 2026-10-17\nrows: [WS-17]\nprs: []\n---\n# Test\n')
    monkeypatch.setattr(logic, 'ROADMAP_LOG_MAX_FILES', 2)
    with pytest.raises(logic.RepoPathError, match='file limit'):
        logic._roadmap_snapshot(tmp_path, card('WS-17'))
    monkeypatch.setattr(logic, 'ROADMAP_LOG_MAX_FILES', 255)
    monkeypatch.setattr(logic, 'ROADMAP_LOG_TOTAL_MAX_BYTES', 10)
    with pytest.raises(logic.RepoPathError, match='total byte limit'):
        logic._roadmap_snapshot(tmp_path, card('WS-17'))


def test_full_log_capacity_and_one_over_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    (tmp_path / 'ROADMAP.md').write_text(card('WS-17'))
    logs = tmp_path / 'docs/roadmap-log'; logs.mkdir(parents=True)
    for index in range(logic.ROADMAP_LOG_MAX_FILES):
        (logs / f'{index:04}.md').write_text('---\ndate: 2026-11-06\nrows: [WS-17]\n---\n# Evidence\n')
    result = logic.repo_read_file('ROADMAP.md')
    assert result['ok'], result.get('error')
    assert len(result['roadmap']['logs']) == logic.ROADMAP_LOG_MAX_FILES
    (logs / 'overflow.md').write_text('malformed files also count')
    result = logic.repo_read_file('ROADMAP.md')
    assert result['ok'] is False and 'file limit' in result['error']
    assert 'content' not in result and 'roadmap' not in result


def test_log_total_counts_actual_bytes_when_files_grow(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    (tmp_path / 'ROADMAP.md').write_text(card('WS-17'))
    logs = tmp_path / 'docs/roadmap-log'; logs.mkdir(parents=True)
    raw = '---\ndate: 2026-11-06\nrows: [WS-17]\n---\n# Evidence\n'
    for name in ['a.md', 'b.md']:
        (logs / name).write_text(raw)
    original_stat = Path.stat
    def stale_size(path, *args, **kwargs):
        actual = original_stat(path, *args, **kwargs)
        return SimpleNamespace(st_size=1) if path.parent == logs else actual
    monkeypatch.setattr(Path, 'stat', stale_size)
    monkeypatch.setattr(logic, 'ROADMAP_LOG_TOTAL_MAX_BYTES', len(raw.encode()) * 2 - 1)
    result = logic.repo_read_file('ROADMAP.md')
    assert result['ok'] is False and 'total byte limit' in result['error']
    assert 'content' not in result and 'roadmap' not in result


def test_roadmap_snapshot_bound_accepts_growth_but_never_truncates(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    monkeypatch.setattr(logic, '_roadmap_logs', lambda root: ([{'path': 'x', 'blob': 'x' * 600000}], []))
    snapshot = logic._roadmap_snapshot(tmp_path, '')
    assert len(snapshot['logs'][0]['blob']) == 600000
    assert 'cards' not in snapshot and snapshot['schema'] == 'mortimer.roadmap.source.v1'
    monkeypatch.setattr(logic, '_roadmap_logs', lambda root: ([{'path': 'x', 'blob': 'x' * logic.ROADMAP_SNAPSHOT_MAX_BYTES}], []))
    with pytest.raises(logic.RepoPathError, match='no workstreams were silently truncated'):
        logic._roadmap_snapshot(tmp_path, '')


def _compact(tmp_path, monkeypatch, text):
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    (tmp_path / 'ROADMAP.md').write_text(text)
    return logic.repo_read_file('ROADMAP.md')


def test_expand_roadmap_snapshot_rejects_mismatch_schema_and_extra_keys(tmp_path, monkeypatch):
    import copy
    import pytest
    result = _compact(tmp_path, monkeypatch, card('WS-01'))
    source = result['roadmap']
    frozen = copy.deepcopy(source)
    full = logic.expand_roadmap_snapshot(result['content'], source)
    assert source == frozen and full['schema'] == 'mortimer.roadmap.v1'
    with pytest.raises(ValueError):
        logic.expand_roadmap_snapshot(result['content'] + ' ', source)
    for bad in ({**source, 'schema': 'mortimer.roadmap.v1'}, {**source, 'cards': []},
                {k: v for k, v in source.items() if k != 'logs'}, [], None):
        with pytest.raises(ValueError):
            logic.expand_roadmap_snapshot(result['content'], bad)


def test_real_repo_expanded_snapshot_equals_former_full_snapshot(monkeypatch):
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(root))
    result = logic.repo_read_file('ROADMAP.md')
    assert result['ok'], result.get('error')
    compact = result['roadmap']
    assert 'cards' not in compact
    cards, card_issues = logic._roadmap_cards(result['content'])
    expected = {'schema': 'mortimer.roadmap.v1', 'provenance': compact['provenance'], 'cards': cards,
                'logs': compact['logs'], 'issues': card_issues + compact['issues']}
    assert logic.expand_roadmap_snapshot(result['content'], compact) == expected


def test_skipped_oversize_logs_still_count_toward_declared_total(tmp_path, monkeypatch):
    monkeypatch.setenv('JARVIS_REPO_ROOT', str(tmp_path))
    (tmp_path / 'ROADMAP.md').write_text(card('WS-17'))
    logs = tmp_path / 'docs/roadmap-log'; logs.mkdir(parents=True)
    for name in ['a.md', 'b.md']:
        (logs / name).write_text('x' * 20)
    monkeypatch.setattr(logic, 'REPO_READ_MAX_BYTES', 10)
    monkeypatch.setattr(logic, 'ROADMAP_LOG_TOTAL_MAX_BYTES', 30)
    result = logic.repo_read_file('ROADMAP.md')
    assert result['ok'] is False and 'total byte limit' in result['error']
    assert 'content' not in result and 'roadmap' not in result


def test_secondary_index_preserves_full_source_and_console_filter_fields():
    extra = """- **Where:** codex/東京 and claude/été
- **Where:** historical branch
- **Scope:** redesign
- **Implemented by:** kimi
- **Future label:** €"""
    raw = card("WS-32", status="claimed today", owner="Larry and Codex", extra=extra)
    cards, issues = logic._roadmap_cards(raw)
    row, = cards
    assert row["owner"] == "Larry and Codex"
    assert row["details"] == raw.rstrip("\n")
    assert "Owner" not in row["fields"] and "Where" not in row["fields"]
    assert row["fields"]["Status"] == row["status"] == "claimed today"
    assert row["fields"]["Scope"] == "redesign"
    assert row["fields"]["Next step"] == "larry: review"
    assert row["fields"]["Implemented by"] == "kimi"
    assert row["fields"]["Future label"] == "€"
    assert any("duplicate Where" in issue for issue in issues)
