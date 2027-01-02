import httpx

from mem0.utils.http import build_http_client


def test_build_http_client_normalizes_plain_scheme_proxy_keys():
    client = build_http_client(
        {"http": "http://127.0.0.1:8080", "https": "http://127.0.0.1:8443"}
    )
    assert isinstance(client, httpx.Client)
    try:
        mount_patterns = {pattern.pattern for pattern in client._mounts}
        assert "http://" in mount_patterns
        assert "https://" in mount_patterns
    finally:
        client.close()


def test_build_http_client_preserves_scheme_with_slashes_and_string_proxy():
    client_dict = build_http_client({"http://": "http://127.0.0.1:8080"})
    assert isinstance(client_dict, httpx.Client)
    client_dict.close()

    client_str = build_http_client("http://127.0.0.1:8080")
    assert isinstance(client_str, httpx.Client)
    client_str.close()

    assert build_http_client(None) is None
    assert build_http_client({}) is None
