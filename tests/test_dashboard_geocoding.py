from types import SimpleNamespace
from unittest.mock import Mock


def test_validate_location_input_rejects_known_bad_values(dashboard_module):
    empty_result = dashboard_module.validate_location_input("")
    placeholder_result = dashboard_module.validate_location_input("test")
    short_result = dashboard_module.validate_location_input("Abc")

    assert empty_result["error_code"] == "EMPTY_LOCATION"
    assert placeholder_result["error_code"] == "MATCH_REJECTED_LOW_CONFIDENCE"
    assert short_result["error_code"] == "MATCH_REJECTED_LOW_CONFIDENCE"
    assert dashboard_module.validate_location_input("San Francisco, CA") is None


def test_build_geocode_candidates_expands_location_without_duplicates(dashboard_module):
    candidates = dashboard_module.build_geocode_candidates("Austin, TX, Travis County")

    assert candidates == [
        "Austin, TX, Travis County",
        "Austin, TX, Travis County, USA",
        "TX, Travis County",
        "TX, Travis County, USA",
    ]


def test_cached_geocode_returns_validation_error_without_geocoder_call(dashboard_module, monkeypatch):
    geocode_mock = Mock()
    monkeypatch.setattr(dashboard_module, "_rate_limited_geocode", geocode_mock)

    result = dashboard_module.cached_geocode("unknown")

    assert result["error_code"] == "MATCH_REJECTED_LOW_CONFIDENCE"
    geocode_mock.assert_not_called()


def test_cached_geocode_returns_exact_match(dashboard_module, monkeypatch):
    monkeypatch.setattr(
        dashboard_module,
        "_rate_limited_geocode",
        Mock(return_value=SimpleNamespace(latitude=30.2672, longitude=-97.7431)),
    )

    result = dashboard_module.cached_geocode("Austin, TX")

    assert result == {
        "latitude": 30.2672,
        "longitude": -97.7431,
        "query": "Austin, TX",
        "reason": "Matched geocoder result",
        "error_code": "OK_EXACT_MATCH",
    }


def test_cached_geocode_returns_fallback_match_after_initial_miss(dashboard_module, monkeypatch):
    responses = [None, None, SimpleNamespace(latitude=32.7767, longitude=-96.7970)]
    monkeypatch.setattr(dashboard_module, "_rate_limited_geocode", Mock(side_effect=responses))

    result = dashboard_module.cached_geocode("Dallas")

    assert result["query"] == "Dallas, USA"
    assert result["error_code"] == "OK_FALLBACK_MATCH"


def test_cached_geocode_returns_exception_details_after_retries(dashboard_module, monkeypatch):
    monkeypatch.setattr(dashboard_module.time, "sleep", Mock())
    monkeypatch.setattr(dashboard_module, "_rate_limited_geocode", Mock(side_effect=RuntimeError("boom")))

    result = dashboard_module.cached_geocode("Austin, TX")

    assert result["latitude"] is None
    assert result["error_code"] == "GEOCODER_EXCEPTION"
    assert "RuntimeError: boom" in result["reason"]


def test_load_geocode_cache_returns_empty_when_missing(dashboard_module, monkeypatch, tmp_path):
    monkeypatch.setattr(dashboard_module, "GEOCODE_CACHE_PATH", str(tmp_path / "missing.json"))

    assert dashboard_module.load_geocode_cache() == {}


def test_load_geocode_cache_retries_io_errors(dashboard_module, monkeypatch, caplog):
    monkeypatch.setattr(dashboard_module, "GEOCODE_CACHE_PATH", "cache.json")
    monkeypatch.setattr(dashboard_module.os.path, "exists", Mock(return_value=True))
    monkeypatch.setattr(dashboard_module.time, "sleep", Mock())
    monkeypatch.setattr("builtins.open", Mock(side_effect=PermissionError("denied")))

    assert dashboard_module.load_geocode_cache() == {}
    assert "Failed to load geocode cache after retries" in caplog.text


def test_load_geocode_cache_returns_empty_for_invalid_json(dashboard_module, monkeypatch, tmp_path):
    cache_path = tmp_path / "cache.json"
    cache_path.write_text("{bad json")
    monkeypatch.setattr(dashboard_module, "GEOCODE_CACHE_PATH", str(cache_path))

    assert dashboard_module.load_geocode_cache() == {}


def test_load_geocode_cache_handles_unexpected_exception(dashboard_module, monkeypatch):
    monkeypatch.setattr(dashboard_module, "GEOCODE_CACHE_PATH", "cache.json")
    monkeypatch.setattr(dashboard_module.os.path, "exists", Mock(return_value=True))
    monkeypatch.setattr("builtins.open", Mock(side_effect=RuntimeError("boom")))

    assert dashboard_module.load_geocode_cache() == {}


def test_save_geocode_cache_writes_json_atomically(dashboard_module, monkeypatch, tmp_path):
    cache_path = tmp_path / "cache.json"
    monkeypatch.setattr(dashboard_module, "GEOCODE_CACHE_PATH", str(cache_path))

    dashboard_module.save_geocode_cache({"case-1": {"latitude": 1.0, "longitude": 2.0}})

    saved = dashboard_module.read_json_data(cache_path)
    assert saved == {"case-1": {"latitude": 1.0, "longitude": 2.0}}


def test_save_geocode_cache_retries_io_errors(dashboard_module, monkeypatch, caplog):
    monkeypatch.setattr(dashboard_module.time, "sleep", Mock())
    monkeypatch.setattr(dashboard_module.tempfile, "mkstemp", Mock(side_effect=PermissionError("denied")))

    dashboard_module.save_geocode_cache({"case-1": {}})

    assert dashboard_module.time.sleep.call_count == 3
    assert "Failed to save geocode cache after retries" in caplog.text


def test_save_geocode_cache_handles_unexpected_exception(dashboard_module, monkeypatch):
    monkeypatch.setattr(dashboard_module.tempfile, "mkstemp", Mock(side_effect=RuntimeError("boom")))

    dashboard_module.save_geocode_cache({"case-1": {}})


def test_clear_failed_geocode_entries_removes_only_requested_cases(dashboard_module, monkeypatch):
    saved_payloads = []
    monkeypatch.setattr(
        dashboard_module,
        "load_geocode_cache",
        Mock(return_value={"1": {"latitude": None}, "2": {"latitude": 1.0}}),
    )
    monkeypatch.setattr(dashboard_module, "save_geocode_cache", Mock(side_effect=saved_payloads.append))

    dashboard_module.clear_failed_geocode_entries(["1", "missing"])

    assert saved_payloads == [{"2": {"latitude": 1.0}}]


def test_get_coords_for_cases_uses_cached_coordinates_without_geocoding(dashboard_module, monkeypatch):
    cache = {
        "case-1": {
            "location": "Austin, TX",
            "latitude": 30.2672,
            "longitude": -97.7431,
            "ts": 123,
        }
    }
    geocode_mock = Mock()
    monkeypatch.setattr(dashboard_module, "load_geocode_cache", Mock(return_value=cache))
    monkeypatch.setattr(dashboard_module, "save_geocode_cache", Mock())
    monkeypatch.setattr(dashboard_module, "cached_geocode", geocode_mock)

    coords, failures = dashboard_module.get_coords_for_cases(["case-1"], ["Austin, TX"])

    assert coords == [(30.2672, -97.7431)]
    assert failures == []
    geocode_mock.assert_not_called()


def test_get_coords_for_cases_records_validation_failures(dashboard_module, monkeypatch):
    saved_payloads = []
    monkeypatch.setattr(dashboard_module.time, "time", Mock(return_value=1_000))
    monkeypatch.setattr(dashboard_module, "load_geocode_cache", Mock(return_value={}))
    monkeypatch.setattr(dashboard_module, "save_geocode_cache", Mock(side_effect=saved_payloads.append))

    coords, failures = dashboard_module.get_coords_for_cases(["case-1"], ["unknown"])

    assert coords == [(None, None)]
    assert failures[0]["error_code"] == "MATCH_REJECTED_LOW_CONFIDENCE"
    assert saved_payloads[0]["case-1"]["ts"] == 1000


def test_get_coords_for_cases_respects_retry_cooldown(dashboard_module, monkeypatch):
    current_time = 1_000
    cache = {
        "case-1": {
            "location": "Austin, TX",
            "latitude": None,
            "longitude": None,
            "query": "Austin, TX",
            "reason": "No match returned by geocoder",
            "error_code": "LOCATION_NOT_FOUND",
            "ts": current_time - 60,
        }
    }
    monkeypatch.setattr(dashboard_module.time, "time", Mock(return_value=current_time))
    monkeypatch.setattr(dashboard_module, "load_geocode_cache", Mock(return_value=cache))
    monkeypatch.setattr(dashboard_module, "save_geocode_cache", Mock())
    monkeypatch.setattr(dashboard_module, "cached_geocode", Mock())

    coords, failures = dashboard_module.get_coords_for_cases(["case-1"], ["Austin, TX"])

    assert coords == [(None, None)]
    assert failures[0]["error_code"] == "RETRY_COOLDOWN_ACTIVE"
    dashboard_module.cached_geocode.assert_not_called()


def test_get_coords_for_cases_updates_cache_for_new_results(dashboard_module, monkeypatch):
    saved_payloads = []
    monkeypatch.setattr(dashboard_module.time, "time", Mock(return_value=5_000))
    monkeypatch.setattr(dashboard_module, "load_geocode_cache", Mock(return_value={}))
    monkeypatch.setattr(dashboard_module, "save_geocode_cache", Mock(side_effect=saved_payloads.append))
    monkeypatch.setattr(
        dashboard_module,
        "cached_geocode",
        Mock(
            return_value={
                "latitude": 29.7604,
                "longitude": -95.3698,
                "query": "Houston, TX",
                "reason": "Matched geocoder result",
                "error_code": "OK_EXACT_MATCH",
            }
        ),
    )

    coords, failures = dashboard_module.get_coords_for_cases(["case-2"], ["Houston, TX"])

    assert coords == [(29.7604, -95.3698)]
    assert failures == []
    assert saved_payloads == [
        {
            "case-2": {
                "location": "Houston, TX",
                "latitude": 29.7604,
                "longitude": -95.3698,
                "query": "Houston, TX",
                "reason": "Matched geocoder result",
                "error_code": "OK_EXACT_MATCH",
                "ts": 5000,
            }
        }
    ]


def test_get_coords_for_cases_records_failed_geocode_result(dashboard_module, monkeypatch):
    saved_payloads = []
    location = "123 Example Road, Austin, TX"
    monkeypatch.setattr(dashboard_module.time, "time", Mock(return_value=7_000))
    monkeypatch.setattr(dashboard_module, "load_geocode_cache", Mock(return_value={}))
    monkeypatch.setattr(dashboard_module, "save_geocode_cache", Mock(side_effect=saved_payloads.append))
    monkeypatch.setattr(
        dashboard_module,
        "cached_geocode",
        Mock(
            return_value={
                "latitude": None,
                "longitude": None,
                "query": location,
                "reason": "No match returned by geocoder",
                "error_code": "LOCATION_NOT_FOUND",
            }
        ),
    )

    coords, failures = dashboard_module.get_coords_for_cases(["case-3"], [location])

    assert coords == [(None, None)]
    assert failures == [
        {
            "case_number": "case-3",
            "location": location,
            "query": location,
            "reason": "No match returned by geocoder",
            "error_code": "LOCATION_NOT_FOUND",
            "retry_after_seconds": 300,
        }
    ]
    assert saved_payloads[0]["case-3"]["ts"] == 7000


def test_build_map_data_filters_missing_coords_and_assigns_color(dashboard_module, monkeypatch):
    df = dashboard_module.pd.DataFrame(
        [
            {"case_number": "1", "location": "Austin, TX", "category": "fire", "situation": "Alarm"},
            {"case_number": "2", "location": "Unknown", "category": "medical", "situation": "Checkup"},
        ]
    )
    monkeypatch.setattr(
        dashboard_module,
        "get_coords_for_cases",
        Mock(return_value=([(30.2672, -97.7431), (None, None)], [{"case_number": "2"}])),
    )

    map_data, failures = dashboard_module.build_map_data(df)

    assert list(map_data["case_number"]) == ["1"]
    assert list(map_data["color"]) == ["orange"]
    assert failures == [{"case_number": "2"}]


def test_render_map_fragment_refreshes_empty_map_state(dashboard_module, monkeypatch):
    button_values = iter([True, False])
    monkeypatch.setattr(dashboard_module.st, "button", Mock(side_effect=lambda *args, **kwargs: next(button_values)))
    dashboard_module.st.session_state.clear()
    dashboard_module.st.session_state.update({
        "latest_df": dashboard_module.pd.DataFrame(),
        "latest_data_signature": "sig-1",
        "map_data": None,
        "map_failures": ["old"],
        "map_last_refreshed_at": None,
        "map_refreshed_signature": None,
        "map_center": dashboard_module.DEFAULT_MAP_CENTER,
    })
    monkeypatch.setattr(dashboard_module.time, "time", Mock(return_value=2_000))
    write_mock = Mock()
    monkeypatch.setattr(dashboard_module.st, "write", write_mock)

    dashboard_module.render_map_fragment.__wrapped__()

    assert dashboard_module.st.session_state["map_data"].empty
    assert dashboard_module.st.session_state["map_failures"] == []
    assert dashboard_module.st.session_state["map_refreshed_signature"] == "sig-1"
    write_mock.assert_called_once_with("No valid locations to display on the map.")


def test_render_map_fragment_shows_stale_hint_and_failure_table_without_markers(dashboard_module, monkeypatch):
    button_values = iter([False, False, False])
    info_mock = Mock()
    warning_mock = Mock()
    dataframe_mock = Mock()
    monkeypatch.setattr(dashboard_module.st, "button", Mock(side_effect=lambda *args, **kwargs: next(button_values)))
    monkeypatch.setattr(dashboard_module.st, "info", info_mock)
    monkeypatch.setattr(dashboard_module.st, "warning", warning_mock)
    monkeypatch.setattr(dashboard_module.st, "dataframe", dataframe_mock)
    dashboard_module.st.session_state.clear()
    dashboard_module.st.session_state.update({
        "latest_df": dashboard_module.pd.DataFrame([{"case_number": "1"}]),
        "latest_data_signature": "sig-new",
        "map_data": dashboard_module.pd.DataFrame(),
        "map_failures": [{"case_number": "2", "location": "Unknown", "reason": "No match", "query": "Unknown", "error_code": "LOCATION_NOT_FOUND", "retry_after_seconds": 300}],
        "map_last_refreshed_at": 2_000,
        "map_refreshed_signature": "sig-old",
        "map_center": (10.0, 10.0),
    })

    dashboard_module.render_map_fragment.__wrapped__()

    info_mock.assert_any_call("Dashboard data changed. Press Refresh map to update locations.")
    info_mock.assert_any_call("Press Refresh map to load or update map locations.")
    warning_mock.assert_called_once()
    assert dataframe_mock.call_count == 2


def test_render_map_fragment_reset_position_restores_default_center(dashboard_module, monkeypatch):
    button_values = iter([False, True])
    monkeypatch.setattr(dashboard_module.st, "button", Mock(side_effect=lambda *args, **kwargs: next(button_values)))
    dashboard_module.st.session_state.clear()
    dashboard_module.st.session_state.update({
        "latest_df": None,
        "latest_data_signature": None,
        "map_data": dashboard_module.pd.DataFrame(),
        "map_failures": [],
        "map_last_refreshed_at": None,
        "map_refreshed_signature": None,
        "map_center": (10.0, 10.0),
    })

    dashboard_module.render_map_fragment.__wrapped__()

    assert dashboard_module.st.session_state["map_center"] == dashboard_module.DEFAULT_MAP_CENTER


def test_render_map_fragment_refreshes_with_latest_dataframe(dashboard_module, monkeypatch):
    button_values = iter([True, False])
    info_mock = Mock()
    build_map_data_mock = Mock(return_value=(dashboard_module.pd.DataFrame(), []))
    monkeypatch.setattr(dashboard_module.st, "button", Mock(side_effect=lambda *args, **kwargs: next(button_values)))
    monkeypatch.setattr(dashboard_module.st, "info", info_mock)
    monkeypatch.setattr(dashboard_module, "build_map_data", build_map_data_mock)
    monkeypatch.setattr(dashboard_module.time, "time", Mock(return_value=3_000))
    dashboard_module.st.session_state.clear()
    dashboard_module.st.session_state.update({
        "latest_df": dashboard_module.pd.DataFrame([{"case_number": "1", "location": "Austin, TX"}]),
        "latest_data_signature": "sig-3",
        "map_data": dashboard_module.pd.DataFrame(),
        "map_failures": [],
        "map_last_refreshed_at": None,
        "map_refreshed_signature": None,
        "map_center": dashboard_module.DEFAULT_MAP_CENTER,
    })

    dashboard_module.render_map_fragment.__wrapped__()

    build_map_data_mock.assert_called_once()
    assert dashboard_module.st.session_state["map_failures"] == []
    assert dashboard_module.st.session_state["map_last_refreshed_at"] == 3000
    assert dashboard_module.st.session_state["map_refreshed_signature"] == "sig-3"
    info_mock.assert_called_once_with("Press Refresh map to load or update map locations.")


def test_render_map_fragment_retry_failed_geocodes_from_map_view(dashboard_module, monkeypatch):
    button_values = iter([False, False, True])
    clear_failed_mock = Mock()
    rerun_mock = Mock()
    cached_clear_mock = Mock()
    marker_add_mock = Mock()
    map_object = object()
    monkeypatch.setattr(dashboard_module.st, "button", Mock(side_effect=lambda *args, **kwargs: next(button_values)))
    monkeypatch.setattr(dashboard_module.st, "rerun", rerun_mock)
    monkeypatch.setattr(dashboard_module, "clear_failed_geocode_entries", clear_failed_mock)
    monkeypatch.setattr(dashboard_module.cached_geocode, "clear", cached_clear_mock)
    monkeypatch.setattr(dashboard_module, "folium_static", Mock())
    monkeypatch.setattr(dashboard_module.folium, "Map", Mock(return_value=map_object))
    monkeypatch.setattr(dashboard_module, "MarkerCluster", Mock(return_value=SimpleNamespace(add_to=Mock(return_value="cluster"))))
    monkeypatch.setattr(dashboard_module.folium, "Marker", Mock(return_value=SimpleNamespace(add_to=marker_add_mock)))
    monkeypatch.setattr(dashboard_module.folium, "Icon", Mock(return_value="icon"))
    dashboard_module.st.session_state.clear()
    dashboard_module.st.session_state.update({
        "latest_df": dashboard_module.pd.DataFrame(),
        "latest_data_signature": "sig-2",
        "map_data": dashboard_module.pd.DataFrame(
            [
                {
                    "latitude": 30.2672,
                    "longitude": -97.7431,
                    "category": "fire",
                    "situation": "Alarm",
                    "case_number": "1",
                }
            ]
        ),
        "map_failures": [{"case_number": "2", "location": "Unknown", "reason": "No match", "query": "Unknown", "error_code": "LOCATION_NOT_FOUND", "retry_after_seconds": 300}],
        "map_last_refreshed_at": 2_000,
        "map_refreshed_signature": "sig-2",
        "map_center": dashboard_module.DEFAULT_MAP_CENTER,
    })

    dashboard_module.render_map_fragment.__wrapped__()

    clear_failed_mock.assert_called_once_with(["2"])
    cached_clear_mock.assert_called_once_with()
    rerun_mock.assert_called_once_with()


def test_render_map_fragment_renders_markers_and_failures(dashboard_module, monkeypatch):
    button_values = iter([False, False, False])
    warning_mock = Mock()
    dataframe_mock = Mock()
    folium_static_mock = Mock()
    marker_add_mock = Mock()
    marker_cluster_add_mock = Mock(return_value="cluster")
    map_object = object()

    monkeypatch.setattr(dashboard_module.st, "button", Mock(side_effect=lambda *args, **kwargs: next(button_values)))
    monkeypatch.setattr(dashboard_module.st, "warning", warning_mock)
    monkeypatch.setattr(dashboard_module.st, "dataframe", dataframe_mock)
    monkeypatch.setattr(dashboard_module, "folium_static", folium_static_mock)
    monkeypatch.setattr(dashboard_module.folium, "Map", Mock(return_value=map_object))
    monkeypatch.setattr(dashboard_module, "MarkerCluster", Mock(return_value=SimpleNamespace(add_to=marker_cluster_add_mock)))
    monkeypatch.setattr(
        dashboard_module.folium,
        "Marker",
        Mock(return_value=SimpleNamespace(add_to=marker_add_mock)),
    )
    monkeypatch.setattr(dashboard_module.folium, "Icon", Mock(return_value="icon"))
    dashboard_module.st.session_state.clear()
    dashboard_module.st.session_state.update({
        "latest_df": dashboard_module.pd.DataFrame(),
        "latest_data_signature": "sig-2",
        "map_data": dashboard_module.pd.DataFrame(
            [
                {
                    "latitude": 30.2672,
                    "longitude": -97.7431,
                    "category": "fire",
                    "situation": "Alarm",
                    "case_number": "1",
                }
            ]
        ),
        "map_failures": [{"case_number": "2", "location": "Unknown", "reason": "No match", "query": "Unknown", "error_code": "LOCATION_NOT_FOUND", "retry_after_seconds": 300}],
        "map_last_refreshed_at": 2_000,
        "map_refreshed_signature": "sig-2",
        "map_center": dashboard_module.DEFAULT_MAP_CENTER,
    })

    dashboard_module.render_map_fragment.__wrapped__()

    folium_static_mock.assert_called_once_with(map_object)
    marker_add_mock.assert_called_once_with("cluster")
    warning_mock.assert_called_once()
    dataframe_mock.assert_called_once()