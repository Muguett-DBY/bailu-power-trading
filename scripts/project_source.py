"""Read project import sources with the same bounds for files and downloads."""

import http.client
import ipaddress
import socket
from urllib.parse import quote, unquote, urljoin, urlsplit


MAX_SOURCE_BYTES = 128 * 1024 * 1024
REDIRECTS = {301, 302, 303, 307, 308}


def bounded_read(stream) -> bytes:
    data = stream.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise ValueError(f"单个资料不能超过 {MAX_SOURCE_BYTES // (1024 * 1024)} MiB")
    if not data:
        raise ValueError("资料为空")
    return data


def public_url(url: str):
    parts = urlsplit(url)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.port not in {None, 80, 443}):
        raise ValueError("在线来源须为无登录凭据的公开 HTTP(S) 地址，使用标准 Web 端口")
    return parts


def connect_public(address, timeout, source_address):
    # Connect to an address from this same DNS lookup. Redirects repeat this check.
    addresses = dict.fromkeys(
        ipaddress.ip_address(entry[4][0]) for entry in socket.getaddrinfo(*address, type=socket.SOCK_STREAM)
    )
    if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
        raise ValueError("在线来源只允许公共网络地址")
    last_error = None
    for ip in addresses:
        try:
            return socket.create_connection((str(ip), address[1]), timeout, source_address)
        except OSError as error:
            last_error = error
    raise last_error


def fetch_source(url: str) -> tuple[str, str, bytes, str, str | None]:
    current = url
    for _ in range(6):
        parts = public_url(current)
        transport = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        connection = transport(parts.hostname, parts.port or transport.default_port, timeout=20)
        connection._create_connection = connect_public
        try:
            target = quote(parts.path or "/", safe="/%:@!$&'()*+,;=-._~")
            if parts.query:
                target += "?" + quote(parts.query, safe="/%?:@!$&'()*+,;=-._~")
            connection.request("GET", target, headers={"Accept": "*/*", "User-Agent": "Bailu-Knowledge/1.0"})
            response = connection.getresponse()
            location = response.getheader("Location")
            if response.status in REDIRECTS and location:
                next_url = urljoin(current, location)
                if parts.scheme == "https" and public_url(next_url).scheme != "https":
                    raise ValueError("在线来源从 HTTPS 重定向到不加密的地址")
                current = next_url
                continue
            if not 200 <= response.status < 300:
                raise ValueError(f"在线来源返回 HTTP {response.status}")
            headers = response.headers
            filename = headers.get_filename() or unquote(parts.path.rsplit("/", 1)[-1])
            return current, filename, bounded_read(response), headers.get_content_type(), headers.get_content_charset()
        finally:
            connection.close()
    raise ValueError("在线来源重定向次数超限")
