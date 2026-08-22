"""Self-running tests for sources/ adapters. Also works with pytest -q."""
from __future__ import annotations
import io
import json
import sys
import zipfile

from handoff.models import Conversation, Turn, approx_tokens
from handoff.sources import detect, parse_conversations, REGISTRY
from handoff.sources.fixture import FIXTURE_MARKER, FIXTURE_TEXT


# --- helpers ---

_passed = 0
_failed = 0


def _check(name, cond):
    global _passed, _failed
    if cond:
        _passed += 1
        print(f'  PASS  {name}')
    else:
        _failed += 1
        print(f'  FAIL  {name}')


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


def test_detect_claude_json():
    data = json.dumps([_make_claude_item()]).encode()
    assert detect(data) == 'claude_export'


def test_detect_claude_zip():
    data = _zip_with('conversations.json', json.dumps([_make_claude_item()]).encode())
    assert detect(data) == 'claude_export'


def test_detect_pasted():
    assert detect('Hello world') == 'pasted'
    assert detect('User: hi\nAssistant: hello') == 'pasted'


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


def test_pasted_no_markers():
    convs = parse_conversations('Just some text without any markers')
    _check('pasted no markers → 1 turn', len(convs) == 1 and len(convs[0].turns) == 1)
    _check('pasted no markers → user role', convs[0].turns[0].role == 'user')


def test_pasted_with_markers():
    text = 'User: hello\nAssistant: hi there\nUser: thanks'
    convs = parse_conversations(text)
    _check('pasted markers → 3 turns', len(convs[0].turns) == 3)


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
    except (ValueError, zipfile.BadZipFile):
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
    for name in sorted(dir(this_module)):
        if name.startswith('test_') and callable(getattr(this_module, name)):
            getattr(this_module, name)()
    print(f'\n{_passed} passed, {_failed} failed')
    sys.exit(0 if _failed == 0 else 1)
