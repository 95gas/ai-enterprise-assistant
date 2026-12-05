from app import _access_token


def test_access_token_is_read_from_http_only_cookie():
    assert _access_token({"HTTP_COOKIE": "access_token=abc123"}, None) == "abc123"


def test_explicit_socket_auth_token_takes_precedence():
    assert (
        _access_token(
            {"HTTP_COOKIE": "access_token=cookie-token"},
            {"token": "socket-token"},
        )
        == "socket-token"
    )
