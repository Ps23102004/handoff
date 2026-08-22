"""Self-running tests for sources/ adapters. Also works with pytest -q."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import sys
from threading import Barrier
import zipfile

# Running this file directly puts handoff/ rather than the repository root on
# sys.path. Add the root only for the self-running acceptance-test entry point.
if __name__ == "__main__" and __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from handoff.sources import detect, parse_conversations, REGISTRY
from handoff.sources.fixture import FIXTURE_TEXT


# --- helpers ---

def _check(name, cond):
    """Assertion helper shared by pytest and the direct test runner."""
    assert cond, name


def _make_chatgpt_item(mapping: dict, title='Test Conv', item_id='chatgpt-0', create_time=1700000000.0):
    return {
        'id': item_id,
        'title': title,
        'create_time': create_time,
        'mapping': mapping,
    }


def _chatgpt_node(node_id, role, text, children_ids=None, content_type='text'):
    """Build a mapping entry with a single message."""
    parts = [text] if content_type == 'text' else None
    return {
        node_id: {
            'message': {
                'author': {'role': role},
                'content': {'content_type': content_type, 'parts': parts},
            },
            'children_ids': children_ids or [],
        }
    }


def _make_chatgpt_json(items) -> bytes:
    return json.dumps(items).encode()


def _zip_with(name: str, content: bytes) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr(name, content)
    return buf.getvalue()


def _make_claude_item(uuid='abc-123', name='Test', messages=None):
    return {
        'uuid': uuid,
        'name': name,
        'created_at': '2024-01-15T10:00:00Z',
        'chat_messages': messages or [],
    }


# --- test functions (pytest-compatible) ---

def test_imports_work():
    """The package-level import from the task brief works."""
    from handoff.sources import detect, parse_conversations, REGISTRY  # noqa: F811
    assert len(REGISTRY) == 4


def test_detect_chatgpt_json():
    item = _make_chatgpt_item({})
    data = _make_chatgpt_json([item])
    assert detect(data) == 'chatgpt_export'


def test_detect_chatgpt_zip():
    item = _make_chatgpt_item({})
    data = _zip_with('conversations.json', _make_chatgpt_json([item]))
    assert detect(data) == 'chatgpt_export'


def test_detect_large_chatgpt_raw_and_zip():
    mapping = _chatgpt_node('n1', 'user', 'x' * 6000)
    raw = _make_chatgpt_json([_make_chatgpt_item(mapping)])
    assert len(raw) > 4096
    for data in (raw, _zip_with('conversations.json', raw)):
        assert detect(data) == 'chatgpt_export'
        assert parse_conversations(data)[0].turns[0].text == 'x' * 6000


def test_detect_chatgpt_skips_malformed_leading_items_raw_and_zip():
    mapping = _chatgpt_node('n1', 'user', 'valid after drift')
    raw = _make_chatgpt_json([None, {'junk': True}, _make_chatgpt_item(mapping, item_id='valid')])
    for data in (raw, _zip_with('conversations.json', raw)):
        assert detect(data) == 'chatgpt_export'
        convs = parse_conversations(data)
        assert [conv.id for conv in convs] == ['valid']
        from handoff.sources.chatgpt_export import ADAPTER as adapter
        assert len(adapter.warnings) == 2


def test_detect_claude_json():
    data = json.dumps([_make_claude_item()]).encode()
    assert detect(data) == 'claude_export'


def test_detect_claude_zip():
    data = _zip_with('conversations.json', json.dumps([_make_claude_item()]).encode())
    assert detect(data) == 'claude_export'


def test_detect_large_claude_raw_and_zip():
    item = _make_claude_item(messages=[{'sender': 'human', 'text': 'x' * 6000}])
    raw = json.dumps([item]).encode()
    assert len(raw) > 4096
    for data in (raw, _zip_with('conversations.json', raw)):
        assert detect(data) == 'claude_export'
        assert parse_conversations(data)[0].turns[0].text == 'x' * 6000


def test_detect_claude_skips_malformed_leading_items_raw_and_zip():
    valid = _make_claude_item(uuid='valid', messages=[{'sender': 'human', 'text': 'hi'}])
    raw = json.dumps([None, {'junk': True}, valid]).encode()
    for data in (raw, _zip_with('conversations.json', raw)):
        assert detect(data) == 'claude_export'
        convs = parse_conversations(data)
        assert [conv.id for conv in convs] == ['valid']
        from handoff.sources.claude_export import ADAPTER as adapter
        assert len(adapter.warnings) == 2


def test_claude_zip_detection_requires_full_shape():
    raw = json.dumps([{'uuid': 'not-enough'}]).encode()
    data = _zip_with('conversations.json', raw)
    try:
        detect(data)
        assert False, 'incomplete Claude shape must not be detected'
    except ValueError:
        pass


def test_detect_pasted():
    assert detect('Hello world') == 'pasted'
    assert detect('User: hi\nAssistant: hello') == 'pasted'
    assert detect('[note] ordinary prose') == 'pasted'


def test_pasted_does_not_swallow_structured_or_container_input():
    for data in ('{}', '[]', '[null, {"unknown": true}]', _zip_with('other.json', b'{}')):
        try:
            detect(data)
            assert False, 'structured/container input must remain unrecognized'
        except ValueError:
            pass


def test_pasted_rejects_truncated_export_json_but_keeps_bracketed_prose():
    malformed_exports = (
        '[{"id":"x","mapping":',
        '[null, {"uuid":"x","chat_messages":',
        '{"create_time": 123, "mapping":',
    )
    for text in malformed_exports:
        try:
            detect(text)
            assert False, 'truncated export JSON must remain unrecognized'
        except ValueError:
            pass
    assert detect('[note] this is ordinary bracketed prose') == 'pasted'


def test_pasted_rejects_generic_malformed_container_prefixes():
    for text in (
        '[{',
        '[{"unknown":',
        '{"unknown":',
        '[1,',
        '[null,',
        '[true,',
        '["value",',
    ):
        try:
            detect(text)
            assert False, 'malformed container prefix must remain unrecognized'
        except ValueError:
            pass
    assert detect('[note] prose') == 'pasted'


def test_detect_fixture():
    assert detect(FIXTURE_TEXT) == 'fixture'


def test_detect_garbage():
    try:
        detect(b'\x00\x01\x02')
        assert False, 'should have raised'
    except ValueError:
        pass


def test_chatgpt_walk_order():
    """children_ids order must be respected, not insertion order.
    Build 3 nodes: root->n2->n3, but insert mapping keys in reverse order.
    """
    # Node n3 (leaf, assistant)
    # Node n2 (user, child=n3)
    # Node n1 (root, user, child=n2)
    # Insert into mapping dict in reverse key order so dict iteration != tree order.
    n3 = _chatgpt_node('n3', 'assistant', 'response', children_ids=[])
    n2 = _chatgpt_node('n2', 'user', 'question', children_ids=['n3'])
    n1 = _chatgpt_node('n1', 'user', 'hello', children_ids=['n2'])
    # Build mapping with n3 first (wrong order)
    mapping = {}
    mapping.update(n3)
    mapping.update(n2)
    mapping.update(n1)

    item = _make_chatgpt_item(mapping)
    convs = parse_conversations(_make_chatgpt_json([item]), kind='chatgpt_export')
    _check('chatgpt walk order', [t.text for t in convs[0].turns] == ['hello', 'question', 'response'])


def test_chatgpt_walk_handles_chain_above_recursion_limit():
    node_count = 1200
    mapping = {}
    for idx in range(node_count):
        mapping[str(idx)] = {
            'message': {
                'author': {'role': 'user' if idx % 2 == 0 else 'assistant'},
                'content': {'content_type': 'text', 'parts': [str(idx)]},
            },
            'children_ids': [str(idx + 1)] if idx + 1 < node_count else [],
        }
    conv = parse_conversations(
        _make_chatgpt_json([_make_chatgpt_item(mapping)]), kind='chatgpt_export'
    )[0]
    assert len(conv.turns) == node_count
    assert [turn.text for turn in conv.turns[:3]] == ['0', '1', '2']
    assert conv.turns[-1].text == str(node_count - 1)


def test_chatgpt_tool_skipped():
    mapping = {}
    mapping.update(_chatgpt_node('n2', 'assistant', 'ok', children_ids=[]))
    mapping.update(_chatgpt_node('n1', 'user', 'search', children_ids=['n2']))
    # Insert a tool node between user and assistant — tool node has no children_ids here,
    # so walk skips it and the chain breaks. Instead, put tool as a sibling.
    tool_node = {
        'tool-1': {
            'message': {
                'author': {'role': 'tool'},
                'content': {'content_type': 'text', 'parts': ['tool output']},
            },
            'children_ids': [],
        }
    }
    mapping.update(tool_node)
    convs = parse_conversations(_make_chatgpt_json([_make_chatgpt_item(mapping)]), kind='chatgpt_export')
    roles = [t.role for t in convs[0].turns]
    _check('chatgpt tool skipped', 'tool' not in roles)


def test_chatgpt_empty_node_skipped():
    mapping = {}
    mapping.update(_chatgpt_node('n2', 'assistant', '  ', children_ids=[]))
    mapping.update(_chatgpt_node('n1', 'user', 'hi', children_ids=['n2']))
    convs = parse_conversations(_make_chatgpt_json([_make_chatgpt_item(mapping)]), kind='chatgpt_export')
    _check('chatgpt empty turn skipped', len(convs[0].turns) == 1)


def test_chatgpt_content_text_fallback_and_all_turn_timestamps():
    mapping = {
        'n1': {
            'message': {
                'author': {'role': 'user'},
                'content': {'content_type': 'text', 'text': 'from text field'},
            },
            'children_ids': ['n2'],
        },
        'n2': {
            'message': {
                'author': {'role': 'assistant'},
                'content': {'content_type': 'text', 'parts': ['from parts']},
            },
            'children_ids': [],
        },
    }
    conv = parse_conversations(
        _make_chatgpt_json([_make_chatgpt_item(mapping)]), kind='chatgpt_export'
    )[0]
    assert [turn.text for turn in conv.turns] == ['from text field', 'from parts']
    assert all(turn.ts == '2023-11-14T22:13:20+00:00' for turn in conv.turns)


def test_chatgpt_schema_drift_skips_with_warnings():
    cases = [
        {'bad-node': None},
        {'bad-message': {'message': 'not-an-object', 'children_ids': []}},
        {'bad-content': {
            'message': {'author': {'role': 'user'}, 'content': ['not-an-object']},
            'children_ids': [],
        }},
        {'bad-time': {
            'message': {
                'author': {'role': 'user'},
                'content': {'content_type': 'text', 'parts': ['safe']},
            },
            'children_ids': [],
        }},
    ]
    from handoff.sources.chatgpt_export import ADAPTER as adapter
    for mapping in cases:
        item = _make_chatgpt_item(mapping)
        if 'bad-time' in mapping:
            item['create_time'] = {'not': 'numeric'}
        convs = parse_conversations(_make_chatgpt_json([item]), kind='chatgpt_export')
        if 'bad-time' in mapping:
            assert convs[0].turns[0].ts is None
            assert adapter.warnings == ['invalid create_time in chatgpt-0']
        else:
            assert convs[0].turns == []
            assert adapter.warnings
            if 'bad-node' in mapping:
                assert adapter.warnings == ["node 'bad-node' is not an object"]


def test_export_top_level_and_item_schema_drift_is_safe():
    from handoff.sources.chatgpt_export import ADAPTER as chatgpt_adapter
    from handoff.sources.claude_export import ADAPTER as claude_adapter

    assert parse_conversations('{}', kind='chatgpt_export') == []
    assert chatgpt_adapter.warnings == ['top-level export is not an array']
    assert parse_conversations('[null]', kind='claude_export') == []
    assert claude_adapter.warnings == ['conversation item 0 is not an object']


def test_chatgpt_unknown_role_warning():
    mapping = {
        'n1': {
            'message': {
                'author': {'role': 'custom_bot'},
                'content': {'content_type': 'text', 'parts': ['beep']},
            },
            'children_ids': [],
        }
    }
    convs = parse_conversations(_make_chatgpt_json([_make_chatgpt_item(mapping)]), kind='chatgpt_export')
    # The unknown role should be warned and the turn skipped.
    from handoff.sources.chatgpt_export import ADAPTER as cga
    _check('chatgpt unknown role warned', len(cga.warnings) > 0)
    _check('chatgpt unknown role skipped', len(convs[0].turns) == 0)


def test_chatgpt_zip_without_json():
    data = _zip_with('other.json', b'{}')
    try:
        parse_conversations(data, kind='chatgpt_export')
        assert False
    except ValueError as e:
        _check('chatgpt zip missing conversations.json', 'conversations.json' in str(e))


def test_chatgpt_zip_empty():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('conversations.json', b'[]')
    data = buf.getvalue()
    convs = parse_conversations(data, kind='chatgpt_export')
    _check('chatgpt empty zip yields empty list', convs == [])


def test_claude_sender_mapping():
    msgs = [
        {'sender': 'human', 'text': 'hi', 'created_at': '2024-01-15T10:00:00Z'},
        {'sender': 'assistant', 'text': 'hello', 'created_at': '2024-01-15T10:01:00Z'},
    ]
    item = _make_claude_item(messages=msgs)
    convs = parse_conversations(json.dumps([item]).encode(), kind='claude_export')
    _check('claude sender map', [t.role for t in convs[0].turns] == ['user', 'assistant'])


def test_claude_unknown_sender_warning():
    msgs = [
        {'sender': 'system_notification', 'text': 'alert'},
        {'sender': 'human', 'text': 'hi'},
    ]
    item = _make_claude_item(messages=msgs)
    convs = parse_conversations(json.dumps([item]).encode(), kind='claude_export')
    from handoff.sources.claude_export import ADAPTER as cla
    _check('claude unknown sender warned', len(cla.warnings) > 0)
    _check('claude unknown sender skipped', len(convs[0].turns) == 1)


def test_claude_empty_text_skipped():
    msgs = [
        {'sender': 'human', 'text': ''},
        {'sender': 'human', 'text': 'hi'},
    ]
    item = _make_claude_item(messages=msgs)
    convs = parse_conversations(json.dumps([item]).encode(), kind='claude_export')
    _check('claude empty text skipped', len(convs[0].turns) == 1)


def test_claude_schema_drift_skips_with_warnings():
    item = _make_claude_item(messages=[
        None,
        'bad',
        {'sender': 'human', 'text': ['bad']},
        {'sender': ['bad'], 'text': 'also bad'},
    ])
    convs = parse_conversations(json.dumps([item]).encode(), kind='claude_export')
    from handoff.sources.claude_export import ADAPTER as adapter
    assert convs[0].turns == []
    assert len(adapter.warnings) == 4


def test_claude_falsey_non_list_messages_warn():
    from handoff.sources.claude_export import ADAPTER as adapter
    for value in (None, 0, '', {}):
        item = {'uuid': 'drift', 'name': 'Drift', 'chat_messages': value}
        convs = parse_conversations(json.dumps([item]), kind='claude_export')
        assert convs[0].turns == []
        assert adapter.warnings == ['chat_messages in drift is not an array']


def test_adapter_warnings_are_isolated_between_threads():
    barrier = Barrier(2)

    def parse_sender(sender):
        barrier.wait()
        item = _make_claude_item(messages=[{'sender': sender, 'text': 'bad'}])
        parse_conversations(json.dumps([item]).encode(), kind='claude_export')
        # Both parses complete before either thread reads warnings. A shared
        # mutable warning list would now expose the same result to both calls.
        barrier.wait()
        from handoff.sources.claude_export import ADAPTER as adapter
        return adapter.warnings

    with ThreadPoolExecutor(max_workers=2) as pool:
        warnings = list(pool.map(parse_sender, ('first_unknown', 'second_unknown')))
    assert "first_unknown" in warnings[0][0]
    assert "second_unknown" in warnings[1][0]


def test_pasted_no_markers():
    convs = parse_conversations('Just some text without any markers')
    _check('pasted no markers → 1 turn', len(convs) == 1 and len(convs[0].turns) == 1)
    _check('pasted no markers → user role', convs[0].turns[0].role == 'user')


def test_pasted_with_markers():
    text = 'User: hello\nAssistant: hi there\nUser: thanks'
    convs = parse_conversations(text)
    _check('pasted markers → 3 turns', len(convs[0].turns) == 3)


def test_pasted_bold_markers_timestamp_and_first_user_title():
    text = '**Assistant:** [10:00] Welcome\n**User:** [10:01] Actual user request'
    conv = parse_conversations(text)[0]
    assert [(turn.role, turn.text) for turn in conv.turns] == [
        ('assistant', 'Welcome'),
        ('user', 'Actual user request'),
    ]
    assert conv.title == 'Actual user request'


def test_fixture_roundtrip():
    convs = parse_conversations(FIXTURE_TEXT)
    _check('fixture yields 1 conv', len(convs) == 1)
    _check('fixture id', convs[0].id == 'fixture-0')
    _check('fixture source', convs[0].source == 'fixture')
    _check('fixture has turns', len(convs[0].turns) >= 10)


def test_fixture_does_not_false_fire():
    """Random chat text should NOT match fixture."""
    # pasted adapter wins (checked before fixture)
    assert detect('User: hi\nAssistant: hello') == 'pasted'


def test_fixture_marker_must_be_exact_first_line():
    for text in (
        'HANDOFF-FIXTURE-v10\nTITLE: Wrong\nUSER: hi',
        '  HANDOFF-FIXTURE-v1\nTITLE: Indented\nUSER: hi',
    ):
        assert detect(text) == 'pasted'
    assert len(FIXTURE_TEXT.split()) >= 1300


def test_fixture_blocks_are_blank_line_separated_and_alternating():
    lines = FIXTURE_TEXT.splitlines()
    marker_indexes = [
        idx for idx, line in enumerate(lines)
        if line.startswith(('USER:', 'ASSISTANT:'))
    ]
    assert marker_indexes
    assert all(lines[idx - 1] == '' for idx in marker_indexes)
    roles = [lines[idx].split(':', 1)[0] for idx in marker_indexes]
    assert roles == ['USER' if idx % 2 == 0 else 'ASSISTANT' for idx in range(len(roles))]


def test_approx_tokens_positive():
    for kind in ('chatgpt_export', 'claude_export', 'pasted', 'fixture'):
        if kind == 'chatgpt_export':
            mapping = {}
            mapping.update(_chatgpt_node('n2', 'assistant', 'world', children_ids=[]))
            mapping.update(_chatgpt_node('n1', 'user', 'hello', children_ids=['n2']))
            data = _make_chatgpt_json([_make_chatgpt_item(mapping)])
        elif kind == 'claude_export':
            data = json.dumps([_make_claude_item(messages=[
                {'sender': 'human', 'text': 'hello world'}
            ])]).encode()
        elif kind == 'pasted':
            data = 'hello world'
        else:
            data = FIXTURE_TEXT
        convs = parse_conversations(data, kind=kind)
        for c in convs:
            _check(f'approx_tokens > 0 for {kind}/{c.id}', c.approx_tokens > 0)


def test_truncated_zip_raises():
    """Truncated ZIP bytes must not crash — ValueError expected."""
    try:
        parse_conversations(b'PK\x03\x04' + b'\x00' * 20)
        assert False
    except ValueError:
        pass


def test_empty_zip_raises_value_error():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w'):
        pass
    try:
        parse_conversations(buf.getvalue())
        assert False, 'empty ZIP should be unrecognized'
    except ValueError:
        pass


def test_garbage_raises():
    try:
        parse_conversations(b'\x00\x01\x02')
        assert False
    except ValueError:
        pass


# --- runner ---

if __name__ == '__main__':
    # Run all test_* functions in module scope.
    this_module = sys.modules[__name__]
    passed = 0
    failed = 0
    for name in sorted(dir(this_module)):
        if name.startswith('test_') and callable(getattr(this_module, name)):
            try:
                getattr(this_module, name)()
                passed += 1
                print(f'PASS {name}')
            except Exception as exc:
                failed += 1
                print(f'FAIL {name}: {exc}')
    print(f'\n{passed} passed, {failed} failed')
    sys.exit(0 if failed == 0 else 1)
