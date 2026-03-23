from unittest.mock import Mock


def test_read_json_data_success(dashboard_module, tmp_path):
    payload = '{"fire": [{"case_number": 1}]}'
    file_path = tmp_path / "data.json"
    file_path.write_text(payload)

    assert dashboard_module.read_json_data(file_path) == {"fire": [{"case_number": 1}]}


def test_read_json_data_missing_file_returns_empty_dict(dashboard_module, tmp_path):
    assert dashboard_module.read_json_data(tmp_path / "missing.json") == {}


def test_read_json_data_invalid_json_returns_empty_dict(dashboard_module, tmp_path):
    file_path = tmp_path / "invalid.json"
    file_path.write_text("{not valid json")

    assert dashboard_module.read_json_data(file_path) == {}


def test_read_json_data_retries_os_errors_then_returns_empty_dict(dashboard_module, monkeypatch, caplog):
    sleep_mock = Mock()
    monkeypatch.setattr(dashboard_module.time, "sleep", sleep_mock)
    monkeypatch.setattr("builtins.open", Mock(side_effect=PermissionError("denied")))

    assert dashboard_module.read_json_data("ignored.json") == {}
    assert sleep_mock.call_count == 3
    assert "Failed to read ignored.json after 3 attempts" in caplog.text


def test_read_json_data_unexpected_exception_returns_empty_dict(dashboard_module, monkeypatch):
    monkeypatch.setattr("builtins.open", Mock(side_effect=RuntimeError("boom")))

    assert dashboard_module.read_json_data("ignored.json") == {}


def test_process_data_normalizes_and_sorts_without_mutation(dashboard_module, sample_json_data):
    original_open_status = sample_json_data["medical"][0]["open_status"]

    df = dashboard_module.process_data(sample_json_data)

    assert list(df["case_number"]) == ["102", "101"]
    assert list(df["stack_rank"]) == [2, 10]
    assert list(df["open_status"]) == ["open", "unknown"]
    assert list(df["category"]) == ["fire", "medical"]
    assert sample_json_data["medical"][0]["open_status"] == original_open_status


def test_process_data_returns_none_when_columns_missing(dashboard_module):
    result = dashboard_module.process_data({"fire": [{"case_number": 1, "location": "Austin"}]})

    assert result is None


def test_build_data_signature_is_stable_for_key_order(dashboard_module):
    first = dashboard_module.build_data_signature({"b": 1, "a": 2})
    second = dashboard_module.build_data_signature({"a": 2, "b": 1})

    assert first == second


def test_get_color_returns_fallback_for_unknown_category(dashboard_module):
    assert dashboard_module.get_color("medical") == "red"
    assert dashboard_module.get_color("other") == "gray"


def test_render_dashboard_fragment_warns_when_no_rows(dashboard_module, monkeypatch):
    warning_mock = Mock()
    monkeypatch.setattr(dashboard_module.st, "warning", warning_mock)
    monkeypatch.setattr(dashboard_module, "read_json_data", Mock(return_value={}))
    dashboard_module.st.session_state.clear()
    dashboard_module.st.session_state.update({
        "data": {},
        "latest_df": None,
        "latest_data_signature": None,
        "map_data": dashboard_module.pd.DataFrame(),
        "map_failures": [],
        "map_last_refreshed_at": None,
        "map_refreshed_signature": None,
        "map_center": dashboard_module.DEFAULT_MAP_CENTER,
    })

    dashboard_module.render_dashboard_fragment.__wrapped__()

    warning_mock.assert_called_once_with("No data available to display.")


def test_render_dashboard_fragment_updates_session_state_and_renders(dashboard_module, sample_json_data, monkeypatch):
    dataframe_mock = Mock()
    pyplot_mock = Mock()
    altair_mock = Mock()
    monkeypatch.setattr(dashboard_module, "read_json_data", Mock(return_value=sample_json_data))
    monkeypatch.setattr(dashboard_module.st, "dataframe", dataframe_mock)
    monkeypatch.setattr(dashboard_module.st, "pyplot", pyplot_mock)
    monkeypatch.setattr(dashboard_module.st, "altair_chart", altair_mock)
    dashboard_module.st.session_state.clear()
    dashboard_module.st.session_state.update({
        "data": {},
        "latest_df": None,
        "latest_data_signature": None,
        "map_data": dashboard_module.pd.DataFrame(),
        "map_failures": [],
        "map_last_refreshed_at": None,
        "map_refreshed_signature": None,
        "map_center": dashboard_module.DEFAULT_MAP_CENTER,
    })

    dashboard_module.render_dashboard_fragment.__wrapped__()

    assert dashboard_module.st.session_state["latest_df"] is not None
    assert dashboard_module.st.session_state["latest_data_signature"] == dashboard_module.build_data_signature(sample_json_data)
    dataframe_mock.assert_called_once()
    pyplot_mock.assert_called_once()
    assert altair_mock.call_count == 2