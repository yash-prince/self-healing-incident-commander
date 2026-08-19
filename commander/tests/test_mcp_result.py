from commander.mcp_result import parse_dict_result, parse_list_result


def test_parse_dict_result():
    raw = [{"type": "text", "text": '{"success": true, "service": "payment"}'}]
    assert parse_dict_result(raw) == {"success": True, "service": "payment"}


def test_parse_dict_result_empty():
    assert parse_dict_result([]) == {}


def test_parse_list_result_multiple_blocks():
    raw = [
        {"type": "text", "text": '{"window_start": "t1", "request_count": 5}'},
        {"type": "text", "text": '{"window_start": "t2", "request_count": 7}'},
    ]
    assert parse_list_result(raw) == [
        {"window_start": "t1", "request_count": 5},
        {"window_start": "t2", "request_count": 7},
    ]


def test_parse_list_result_empty():
    assert parse_list_result([]) == []


def test_parse_list_result_single_item_stays_a_list():
    raw = [{"type": "text", "text": '{"window_start": "t1", "request_count": 5}'}]
    result = parse_list_result(raw)
    assert result == [{"window_start": "t1", "request_count": 5}]
    assert isinstance(result, list)
