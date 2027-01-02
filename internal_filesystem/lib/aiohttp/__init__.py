# MicroPython aiohttp library
# MIT license; Copyright (c) 2023 Carlos Gil

import asyncio
import json as _json
from mpos.net.async_dns import getaddrinfo_async
from .aiohttp_ws import (
    _WSRequestContextManager,
    ClientWebSocketResponse,
    WebSocketClient,
    WSMsgType,
)

HttpVersion10 = "HTTP/1.0"
HttpVersion11 = "HTTP/1.1"

__all__ = (
    "ClientSession",
    "ClientResponse",
    "ChunkedClientResponse",
    "ClientWebSocketResponse",
    "WebSocketClient",
    "WSMsgType",
    "HttpVersion10",
    "HttpVersion11",
)


class ClientResponse:
    def __init__(self, reader):
        self.content = reader

    def _get_header(self, keyname, default):
        for k in self.headers:
            if k.lower() == keyname:
                return self.headers[k]
        return default

    def _decode(self, data):
        c_encoding = self._get_header("content-encoding", None)
        if c_encoding in ("gzip", "deflate", "gzip,deflate"):
            try:
                import deflate
                import io

                if c_encoding == "deflate":
                    with deflate.DeflateIO(io.BytesIO(data), deflate.ZLIB) as d:
                        return d.read()
                elif c_encoding == "gzip":
                    with deflate.DeflateIO(io.BytesIO(data), deflate.GZIP, 15) as d:
                        return d.read()
            except ImportError:
                print("WARNING: deflate module required")
        return data

    async def read(self, sz=-1):
        return self._decode(
            await (self.content.read(sz) if sz == -1 else self.content.readexactly(sz))
        )

    async def text(self, encoding="utf-8"):
        return (await self.read(int(self._get_header("content-length", -1)))).decode(encoding)

    async def json(self):
        return _json.loads(await self.read(int(self._get_header("content-length", -1))))

    def __repr__(self):
        return "<ClientResponse %d %s>" % (self.status, self.headers)


class ChunkedClientResponse(ClientResponse):
    def __init__(self, reader):
        self.content = reader
        self.chunk_size = 0

    async def read(self, sz=4 * 1024 * 1024):
        if self.chunk_size == 0:
            l = await self.content.readline()
            l = l.split(b";", 1)[0]
            self.chunk_size = int(l, 16)
            if self.chunk_size == 0:
                # End of message
                sep = await self.content.readexactly(2)
                assert sep == b"\r\n"
                return b""
        data = await self.content.readexactly(min(sz, self.chunk_size))
        self.chunk_size -= len(data)
        if self.chunk_size == 0:
            sep = await self.content.readexactly(2)
            assert sep == b"\r\n"
        return self._decode(data)

    def __repr__(self):
        return "<ChunkedClientResponse %d %s>" % (self.status, self.headers)


class _RequestContextManager:
    def __init__(self, client, request_co):
        self.reqco = request_co
        self.client = client

    async def __aenter__(self):
        return await self.reqco

    async def __aexit__(self, *args):
        await self.client._reader.aclose()
        return await asyncio.sleep(0)


class ClientSession:
    def __init__(self, base_url="", headers=None, version=HttpVersion10):
        self._reader = None
        self._base_url = base_url
        self._base_headers = {"Connection": "close", "User-Agent": "compat"}
        self._base_headers.update(**(headers or {}))
        self._http_version = version

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return await asyncio.sleep(0)

    # Connection timeout is supported via the timeout parameter on request methods

    async def _request(self, method, url, data=None, json=None, ssl=None, params=None, headers=None, timeout=None):
        if headers is None:
            headers = {}
        redir_cnt = 0
        while redir_cnt < 2:
            reader = await self.request_raw(method, url, data, json, ssl, params, headers, timeout=timeout)

            async def _read_head():
                _headers = []
                redirect_location = None
                sline = await reader.readline()
                sline = sline.split(None, 2)
                status = int(sline[1])
                chunked = False
                while True:
                    line = await reader.readline()
                    if not line or line == b"\r\n":
                        break
                    _headers.append(line)
                    if line.startswith(b"Transfer-Encoding:"):
                        if b"chunked" in line:
                            chunked = True
                    elif line.startswith(b"Location:"):
                        redirect_location = line.rstrip().split(None, 1)[1].decode()
                return status, _headers, chunked, redirect_location

            # Bound the status-line + header read by the same timeout as connect, so
            # a server that accepts the connection then stalls before/while sending
            # headers cannot hang the event loop (and the UI) forever. Body reads are
            # bounded by the caller (e.g. DownloadManager's per-chunk timeout).
            if timeout is not None:
                status, _headers, chunked, redirect_location = await asyncio.wait_for(_read_head(), timeout)
            else:
                status, _headers, chunked, redirect_location = await _read_head()

            if 301 <= status <= 303:
                if redirect_location:
                    url = self._resolve_redirect_url(url, redirect_location)
                redir_cnt += 1
                await reader.aclose()
                continue
            break

        if chunked:
            resp = ChunkedClientResponse(reader)
        else:
            resp = ClientResponse(reader)
        resp.status = status
        resp.headers = _headers
        resp.url = url
        if params:
            resp.url += "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
        try:
            resp.headers = {
                val.split(":", 1)[0]: val.split(":", 1)[-1].strip()
                for val in [hed.decode().strip() for hed in _headers]
            }
        except Exception:
            pass
        self._reader = reader
        return resp

    # Normalize redirect Location values so relative URLs do not break request parsing.
    def _resolve_redirect_url(self, current_url, location):
        if "://" in location:
            return location

        try:
            proto, dummy, host, path = current_url.split("/", 3)
        except ValueError:
            try:
                proto, dummy, host = current_url.split("/", 2)
                path = ""
            except ValueError:
                return location

        if location.startswith("//"):
            return proto + ":" + location

        base_path = "/" + path if path else "/"
        base_path = base_path.split("?", 1)[0].split("#", 1)[0]

        if location.startswith("?") or location.startswith("#"):
            return proto + "//" + host + base_path + location

        if location.startswith("/"):
            return proto + "//" + host + location

        if not base_path.endswith("/"):
            base_path = base_path.rsplit("/", 1)[0] + "/"

        merged = base_path + location
        parts = []
        for p in merged.split("/"):
            if p == "" or p == ".":
                continue
            if p == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(p)

        return proto + "//" + host + "/" + "/".join(parts)

    async def request_raw(
        self,
        method,
        url,
        data=None,
        json=None,
        ssl=None,
        params=None,
        headers=None,
        is_handshake=False,
        version=None,
        timeout=None,
    ):
        # Copy into a fresh dict: this method mutates headers in place (Host,
        # Content-Type, Content-Length), so mutating a caller-shared dict would
        # poison later requests.
        headers = dict(headers) if headers else {}
        if json and isinstance(json, dict):
            data = _json.dumps(json)
        if data is not None and method == "GET":
            method = "POST"
        if params:
            url += "?" + "&".join(f"{k}={params[k]}" for k in sorted(params))
        try:
            proto, dummy, host, path = url.split("/", 3)
        except ValueError:
            proto, dummy, host = url.split("/", 2)
            path = ""

        if proto == "http:":
            port = 80
        elif proto == "https:":
            port = 443
            if ssl is None:
                ssl = True
        else:
            raise ValueError("Unsupported protocol: " + proto)

        if ":" in host:
            host, port = host.split(":", 1)
            port = int(port)

        async def _resolve_and_connect():
            # Warm the DNS resolver off the event-loop thread so the UI stays
            # responsive during the (possibly slow) lookup: getaddrinfo releases the
            # GIL while it waits (modsocket.c:239-253), so the worker thread keeps the
            # loop alive. open_connection() below then resolves from the resolver
            # cache (fast) instead of blocking the loop.
            #
            # We pass the hostname (not a resolved address) to open_connection so TLS
            # SNI and cert validation use the real host. MicroPython getaddrinfo
            # returns the sockaddr as an opaque bytearray (not an (ip, port) tuple),
            # so the address cannot be substituted portably anyway.
            await getaddrinfo_async(host, port)
            return await asyncio.open_connection(host, port, ssl=ssl)

        if timeout is not None:
            reader, writer = await asyncio.wait_for(_resolve_and_connect(), timeout)
        else:
            reader, writer = await _resolve_and_connect()

        # Use protocol 1.0, because 1.1 always allows to use chunked transfer-encoding
        # But explicitly set Connection: close, even though this should be default for 1.0,
        # because some servers misbehave w/o it.
        if version is None:
            version = self._http_version
        if "Host" not in headers:
            headers.update(Host=host)
        if not data:
            query = b"%s /%s %s\r\n%s\r\n" % (
                method,
                path,
                version,
                "\r\n".join(f"{k}: {v}" for k, v in headers.items()) + "\r\n" if headers else "",
            )
        else:
            if json:
                headers.update(**{"Content-Type": "application/json"})
            if isinstance(data, bytes):
                headers.update(**{"Content-Type": "application/octet-stream"})
            else:
                data = data.encode()

            headers.update(**{"Content-Length": len(data)})
            query = b"""%s /%s %s\r\n%s\r\n%s""" % (
                method,
                path,
                version,
                "\r\n".join(f"{k}: {v}" for k, v in headers.items()) + "\r\n",
                data,
            )
        try:
            if timeout is not None:
                await asyncio.wait_for(writer.awrite(query), timeout)
            else:
                await writer.awrite(query)
        except BaseException:
            await writer.aclose()
            raise
        return (reader, writer) if is_handshake else reader

    def request(self, method, url, data=None, json=None, ssl=None, params=None, headers=None, timeout=None):
        return _RequestContextManager(
            self,
            self._request(
                method,
                self._base_url + url,
                data=data,
                json=json,
                ssl=ssl,
                params=params,
                headers=dict(**self._base_headers, **(headers or {})),
                timeout=timeout,
            ),
        )

    def get(self, url, **kwargs):
        return self.request("GET", url, **kwargs)

    def post(self, url, **kwargs):
        return self.request("POST", url, **kwargs)

    def put(self, url, **kwargs):
        return self.request("PUT", url, **kwargs)

    def patch(self, url, **kwargs):
        return self.request("PATCH", url, **kwargs)

    def delete(self, url, **kwargs):
        return self.request("DELETE", url, **kwargs)

    def head(self, url, **kwargs):
        return self.request("HEAD", url, **kwargs)

    def options(self, url, **kwargs):
        return self.request("OPTIONS", url, **kwargs)

    def ws_connect(self, url, ssl=None):
        return _WSRequestContextManager(self, self._ws_connect(url, ssl=ssl))

    async def _ws_connect(self, url, ssl=None):
        ws_client = WebSocketClient(self._base_headers.copy())
        try:
            await ws_client.connect(url, ssl=ssl, handshake_request=self.request_raw)
        except BaseException:
            if ws_client.writer:
                await ws_client.writer.aclose()
            raise
        self._reader = ws_client.reader
        return ClientWebSocketResponse(ws_client)
