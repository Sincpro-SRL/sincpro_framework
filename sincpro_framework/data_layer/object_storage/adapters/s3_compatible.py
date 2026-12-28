"""`S3CompatibleObjectStore`: objects on a bucket of any object storage that speaks the S3 API — AWS,
DigitalOcean Spaces, MinIO, Cloudflare R2, Wasabi.

    S3CompatibleObjectStore("documents", boto3.client("s3", endpoint_url="https://nyc3.digitaloceanspaces.com"))
    S3CompatibleObjectStore("documents", client, prefix="billing/")           every key under a prefix
    S3CompatibleObjectStore("documents", client, put_options={"ServerSideEncryption": "AES256",
                            "StorageClass": "STANDARD_IA", "ACL": "private"})   on every put
    store.put(key, data, "application/pdf", {"by": "ana"}, False, None, CacheControl="max-age=3600")
    S3CompatibleObjectStore("documents", client, transfer_config=TransferConfig(multipart_chunksize=16 * MB))
    store.put(key, a_file, "video/mp4", {}, False, None)       in parts, as the file is read
    store.stream(key)                                          the response's body, unread
    store.presign(key, Access.READ, timedelta(hours=1), ResponseContentDisposition="attachment")
        ->  "https://documents.s3…?X-Amz-Signature=…"   the client gets the bytes from the bucket

Context: the client is the project's — its credentials, region, endpoint, addressing style,
signature version, timeouts, retries (`botocore.config.Config`) — handed in built (`[aws]` brings
boto3); nothing is imported here. What the industry sets once per bucket is the adapter's: the
`prefix` every key lives under, and the `put_options` every put carries — encryption, storage
class, ACL, cache control, tagging — each call's options over them. Every option the API takes
passes as it is: `put`, `get`, `info`, `delete` and `keys` hand them to `put_object`,
`get_object`, `head_object`, `delete_object` and `list_objects_v2`, `presign` to the presigned
call's parameters — an SSE-C key, a `VersionId`, a `Range`. `stream` is `get_object`'s body as
it arrives. A file-like is put through boto3's managed transfer (`upload_fileobj`): parts of
`transfer_config`'s size uploaded as they are read, of any length, from any file — one that cannot
seek too (another object's stream); its options are those `upload_fileobj` takes. Bytes, and a
put `if_absent` — the managed transfer does not carry `IfNoneMatch` — are one `put_object`. Metadata
travels as HTTP headers, so each value is percent-encoded beyond printable ASCII and decoded back
(`"facturación.pdf"` reads as written). When an object expires is one more metadata value,
`sincpro-expires-at`, taken out of `metadata` when read — a name with `-`, never `_`, since Ceph RGW
(DigitalOcean Spaces) answers a `_` as `-`. A bucket's listing does not read it: a lifecycle rule
cleans what expired. A put `if_absent` is a conditional write (`IfNoneMatch="*"`). A failure of the
storage — not a key with nothing under it — is an `ExternalServiceError`.
"""

from collections.abc import Iterator, Mapping
from datetime import datetime, timedelta
from typing import Any, BinaryIO
from urllib.parse import quote, unquote

from sincpro_framework.data_layer.object_storage.domain import exceptions
from sincpro_framework.data_layer.object_storage.domain.object_store import (
    Access,
    ObjectRef,
    ObjectStore,
    ObjectStream,
    StoredObject,
)

MISSING = frozenset({"NoSuchKey", "404", "NotFound"})
"""The error codes an object storage answers for a key with nothing under it."""

HEADER_SAFE = "".join(chr(code) for code in range(0x20, 0x7F) if chr(code) != "%")
"""What a metadata value keeps as it is: printable ASCII but `%` — everything else, an accent or
an emoji, is percent-encoded, since the storage carries metadata as HTTP headers."""

EXPIRES_AT = "sincpro-expires-at"
"""The metadata name an object's `expires_at` travels under, ISO 8601."""

TAKEN = frozenset({"PreconditionFailed", "412", "ConditionalRequestConflict", "409"})
"""The error codes a conditional write answers when another object is, or is being, written."""


def _code(error: Exception) -> str:
    """The error code a botocore error carries — `""` for any other error."""
    response = getattr(error, "response", None) or {}
    return str(response.get("Error", {}).get("Code", ""))


class S3CompatibleObjectStore(ObjectStore):
    """Objects on one bucket of an object storage, under an optional prefix."""

    def __init__(
        self,
        bucket: str,
        client: Any,
        prefix: str = "",
        put_options: Mapping[str, Any] | None = None,
        transfer_config: Any = None,
    ) -> None:
        """`bucket` on `client` — a boto3 client of the S3 API — each key under `prefix`, every
        put with `put_options`, a file put by parts as boto3's `TransferConfig` says — its
        defaults when `None`."""
        self.bucket = bucket
        self.client = client
        self.prefix = prefix
        self.put_options: dict[str, Any] = dict(put_options or {})
        self.transfer_config = transfer_config

    def _failed(
        self, doing: str, key: str, error: Exception
    ) -> exceptions.ExternalServiceError:
        """The storage failed `doing` on `key`."""
        return exceptions.ExternalServiceError(
            f"the object storage failed to {doing} {key} on {self.bucket}: {error}"
        )

    def _ref(self, key: str, answer: Mapping[str, Any]) -> ObjectRef:
        """What a `head_object` or a `get_object` answered of `key`."""
        said = {
            name: unquote(value) for name, value in (answer.get("Metadata") or {}).items()
        }
        expires_at = said.pop(EXPIRES_AT, None)
        return ObjectRef(
            key=key,
            size=int(answer.get("ContentLength", 0)),
            content_type=answer.get("ContentType") or "application/octet-stream",
            metadata=said,
            modified_at=answer.get("LastModified"),
            expires_at=datetime.fromisoformat(expires_at) if expires_at else None,
        )

    def put(
        self,
        key: str,
        data: bytes | BinaryIO,
        content_type: str,
        metadata: Mapping[str, str],
        if_absent: bool,
        expires_at: datetime | None,
        **options: Any,
    ) -> bool:
        said = {**metadata, **({EXPIRES_AT: expires_at.isoformat()} if expires_at else {})}
        arguments = {
            "ContentType": content_type,
            "Metadata": {
                name: quote(value, safe=HEADER_SAFE) for name, value in said.items()
            },
            **self.put_options,
            **options,
        }
        try:
            if isinstance(data, bytes) or if_absent:
                self.client.put_object(
                    Bucket=self.bucket,
                    Key=self.prefix + key,
                    Body=data,
                    **arguments,
                    **({"IfNoneMatch": "*"} if if_absent else {}),
                )
            else:
                self.client.upload_fileobj(
                    data,
                    self.bucket,
                    self.prefix + key,
                    ExtraArgs=arguments,
                    Config=self.transfer_config,
                )
        except Exception as error:
            if if_absent and _code(error) in TAKEN:
                return False
            raise self._failed("put", key, error) from error
        return True

    def stream(self, key: str, **options: Any) -> ObjectStream | None:
        try:
            answer = self.client.get_object(
                Bucket=self.bucket, Key=self.prefix + key, **options
            )
        except Exception as error:
            if _code(error) in MISSING:
                return None
            raise self._failed("get", key, error) from error
        return ObjectStream(answer["Body"], self._ref(key, answer))

    def get(self, key: str, **options: Any) -> StoredObject | None:
        found = self.stream(key, **options)
        if found is None:
            return None
        with found:
            return StoredObject(data=found.read(), ref=found.ref)

    def info(self, key: str, **options: Any) -> ObjectRef | None:
        try:
            answer = self.client.head_object(
                Bucket=self.bucket, Key=self.prefix + key, **options
            )
        except Exception as error:
            if _code(error) in MISSING:
                return None
            raise self._failed("read", key, error) from error
        return self._ref(key, answer)

    def delete(self, key: str, **options: Any) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=self.prefix + key, **options)
        except Exception as error:
            if _code(error) not in MISSING:
                raise self._failed("delete", key, error) from error

    def keys(self, prefix: str, **options: Any) -> Iterator[str]:
        asked = {"Bucket": self.bucket, "Prefix": self.prefix + prefix, **options}
        while True:
            try:
                page = self.client.list_objects_v2(**asked)
            except Exception as error:
                raise self._failed("list", prefix, error) from error
            for found in page.get("Contents", []):
                yield found["Key"].removeprefix(self.prefix)
            if not page.get("IsTruncated"):
                return
            asked["ContinuationToken"] = page["NextContinuationToken"]

    def presign(self, key: str, access: Access, expires_in: timedelta, **options: Any) -> str:
        """A URL the storage signs: GET to read, PUT to write, for `expires_in` — `options`
        among its parameters (the `ContentType` a write must carry, the
        `ResponseContentDisposition` a read answers with)."""
        operation = "put_object" if access is Access.WRITE else "get_object"
        return self.client.generate_presigned_url(
            operation,
            Params={"Bucket": self.bucket, "Key": self.prefix + key, **options},
            ExpiresIn=int(expires_in.total_seconds()),
        )
