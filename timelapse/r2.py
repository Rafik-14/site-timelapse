"""A very small Cloudflare R2 client (S3 protocol). Standard library only."""
import hashlib
import hmac
import io
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit


class R2Error(Exception):
    code = None  # for example NoSuchKey


def sign(method, url_path, query, host, body, key_id, secret, now, digest=None):
    """AWS Signature Version 4 headers, with R2's region "auto"."""
    stamp = f"{now:%Y%m%dT%H%M%SZ}"
    scope = f"{now:%Y%m%d}/auto/s3/aws4_request"
    digest = digest or hashlib.sha256(body).hexdigest()
    names = "host;x-amz-content-sha256;x-amz-date"
    canonical = "\n".join([method, url_path, query, f"host:{host}", f"x-amz-content-sha256:{digest}",
                           f"x-amz-date:{stamp}", "", names, digest])
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = f"AWS4{secret}".encode()
    for part in (f"{now:%Y%m%d}", "auto", "s3", "aws4_request", to_sign):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return {"x-amz-date": stamp, "x-amz-content-sha256": digest,
            "Authorization": f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, "
                             f"SignedHeaders={names}, Signature={key.hex()}"}


class Bucket:
    def __init__(self, settings):
        self.s = settings
        self.host = urlsplit(settings.endpoint).netloc

    def _request(self, method, key="", params=None, body=b"", content_type=None, file=None):
        path = quote(f"/{self.s.bucket}" + (f"/{key}" if key else ""), safe="/-_.~")
        query = "&".join(f"{quote(k, safe='-_.~')}={quote(str(v), safe='-_.~')}"
                         for k, v in sorted((params or {}).items()))
        digest = hashlib.file_digest(file, "sha256").hexdigest() if file else None
        headers = sign(method, path, query, self.host, body, self.s.access_key_id,
                       self.s.secret_access_key, datetime.now(timezone.utc), digest)
        data = None
        if method == "PUT":
            # Sent in small pieces: the timeout then applies to each piece, not to the whole
            # upload, so a large photo still gets through on a slow connection.
            data = file or io.BytesIO(body)
            headers["Content-Length"] = str(data.seek(0, io.SEEK_END))
            headers["Content-Type"] = content_type
            data.seek(0)
        request = urllib.request.Request(self.s.endpoint + path + (f"?{query}" if query else ""),
                                         data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            try:
                code = ET.fromstring(text).findtext("{*}Code") or ET.fromstring(text).findtext("Code")
            except ET.ParseError:
                code = None
            hint = {"RequestTimeTooSkewed": " (the clock on this device is wrong)",
                    "NoSuchBucket": " (check the bucket name)"}.get(code, "")
            if e.code in (401, 403) and not hint:
                hint = " (check the R2 keys and their permissions)"
            error = R2Error(f"R2 answered {e.code} {code or e.reason}{hint}")
            error.code = code
            raise error from None
        except OSError as e:  # no signal, DNS failure, timeout...
            raise R2Error(f"R2 cannot be reached: {getattr(e, 'reason', None) or e}") from None

    def put(self, key, data, content_type):
        self._request("PUT", key, body=data, content_type=content_type)

    def put_file(self, key, path, content_type):
        with open(path, "rb") as file:
            self._request("PUT", key, content_type=content_type, file=file)

    def get(self, key):
        return self._request("GET", key)

    def list(self, prefix, start_after=""):
        """All keys under a prefix, in order."""
        params = {"list-type": 2, "prefix": prefix}
        if start_after:
            params["start-after"] = start_after
        while True:
            page = ET.fromstring(self._request("GET", params=params))
            for key in page.iterfind("{*}Contents/{*}Key"):
                yield key.text
            token = page.findtext("{*}NextContinuationToken")
            if not token:
                return
            params["continuation-token"] = token
