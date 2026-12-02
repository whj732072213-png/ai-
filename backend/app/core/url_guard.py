import ipaddress
import socket
from urllib.parse import urlparse

from app.core.config import settings

METADATA_HOSTS = {"169.254.169.254", "metadata.google.internal", "metadata", "100.100.100.200"}
METADATA_IPS = {ipaddress.ip_address("169.254.169.254"), ipaddress.ip_address("100.100.100.200")}
BLOCKED_NETWORKS = [
    ipaddress.ip_network(net)
    for net in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
]


class SecurityError(Exception):
    pass


def _normalize_ip(ip):
    """把 IPv4-mapped IPv6（如 ::ffff:127.0.0.1）归一为 IPv4，否则可绕过内网封禁。"""
    if ip.version == 6 and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _resolve_ips(host: str) -> set:
    ips = set()
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return ips
    for info in infos:
        address = info[4][0]
        try:
            ips.add(_normalize_ip(ipaddress.ip_address(address)))
        except ValueError:
            continue
    return ips


def _is_blocked_ip(ip) -> bool:
    if ip in METADATA_IPS:
        return True
    for network in BLOCKED_NETWORKS:
        if ip.version == network.version and ip in network:
            return True
    return False


def validate_target(
    url: str,
    *,
    base_host: str | None,
    allow_hosts: list[str] | None = None,
    allow_private: bool | None = None,
) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise SecurityError(f"不支持的协议: {parsed.scheme}")
    host = parsed.hostname
    if not host:
        raise SecurityError("URL 缺少 host")
    host = host.lower()

    explicit = {item.lower() for item in (allow_hosts or [])}
    allowed = set(explicit)
    if base_host:
        allowed.add(base_host.lower())
    if host not in allowed:
        raise SecurityError(f"目标 host 未授权: {host}")

    if host in METADATA_HOSTS:
        raise SecurityError("禁止访问云元数据地址")

    if allow_private is None:
        allow_private = bool(getattr(settings, "allow_private_networks", False))

    ips = _resolve_ips(host)
    if not ips:
        raise SecurityError(f"无法解析 host: {host}")
    if any(ip in METADATA_IPS for ip in ips):
        raise SecurityError(f"禁止访问云元数据地址: {host}")
    if allow_private or host in explicit:
        return
    for ip in ips:
        if _is_blocked_ip(ip):
            raise SecurityError(f"禁止访问内网/保留地址: {host} -> {ip}")


def validate_llm_base_url(url: str) -> None:
    """校验 LLM Base URL。

    与被测目标不同：本地模型（Ollama / vLLM 等 127.0.0.1 服务）是合法用法，
    因此这里不封禁内网地址，只拦截云元数据端点与非 http(s) 协议，
    避免平台被当作 SSRF 跳板去读取实例凭据。

    拦截覆盖：字面量 host 名、点分 IP、十进制/十六进制 IP 写法；
    DNS 可解析时同时按解析结果拦截元数据别名（如 x.nip.io）。
    解析失败不阻断（离线可用、结果确定）。
    """
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https"):
        raise SecurityError(f"LLM Base URL 协议不受支持: {parsed.scheme or '空'}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise SecurityError("LLM Base URL 缺少 host")
    if host in METADATA_HOSTS:
        raise SecurityError("禁止将 LLM Base URL 指向云元数据地址")
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None
        try:
            # 十进制（2852039166）/ 十六进制（0xa9fea9fe）整型 IP 写法
            literal_ip = ipaddress.ip_address(int(host, 0))
        except (ValueError, TypeError):
            literal_ip = None
    if literal_ip is not None and _normalize_ip(literal_ip) in METADATA_IPS:
        raise SecurityError(f"禁止将 LLM Base URL 指向云元数据地址: {host}")
    # DNS 别名（169.254.169.254.nip.io 等）：能解析出元数据地址即拦截；解析失败放行
    resolved = _resolve_ips(host)
    if any(ip in METADATA_IPS for ip in resolved):
        raise SecurityError(f"禁止将 LLM Base URL 指向云元数据地址: {host}")
