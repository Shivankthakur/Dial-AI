from unittest.mock import Mock

import requests


def test_send_post_request_success_shows_success(dashboard_module, monkeypatch):
    monkeypatch.setattr(dashboard_module.requests, "post", Mock(return_value=Mock(status_code=200)))
    success_mock = Mock()
    error_mock = Mock()
    monkeypatch.setattr(dashboard_module.st, "success", success_mock)
    monkeypatch.setattr(dashboard_module.st, "error", error_mock)

    dashboard_module.send_post_request({"case_number": "1"})

    success_mock.assert_called_once_with("POST request successful!")
    error_mock.assert_not_called()


def test_send_post_request_failure_shows_error(dashboard_module, monkeypatch):
    monkeypatch.setattr(dashboard_module.requests, "post", Mock(return_value=Mock(status_code=503)))
    error_mock = Mock()
    monkeypatch.setattr(dashboard_module.st, "error", error_mock)

    dashboard_module.send_post_request({"case_number": "1"})

    error_mock.assert_called_once_with("POST request failed with status code: 503")


def test_send_post_request_handles_request_exception(dashboard_module, monkeypatch):
    monkeypatch.setattr(
        dashboard_module.requests,
        "post",
        Mock(side_effect=requests.exceptions.RequestException("connection refused")),
    )
    error_mock = Mock()
    monkeypatch.setattr(dashboard_module.st, "error", error_mock)

    dashboard_module.send_post_request({"case_number": "1"})

    error_mock.assert_called_once_with("An error occurred: connection refused")