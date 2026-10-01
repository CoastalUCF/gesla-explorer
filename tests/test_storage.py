import io

import pytest

from gesla_explorer.storage import LocalStorage, StorageError
from gesla_explorer.storage.s3 import S3Storage


# ----------------------------------------------------------------- local disk
def test_local_storage_roundtrip(tmp_path):
    storage = LocalStorage(tmp_path)
    storage.write_bytes("folder/a.txt", b"hello world")
    info = storage.stat("folder/a.txt")
    assert info is not None and info.size == 11
    assert storage.read_range("folder/a.txt", 6, 100) == b"world"
    assert storage.read_bytes("folder/a.txt") == b"hello world"
    with storage.open("folder/a.txt") as fh:
        assert fh.read() == b"hello world"
    assert [o.key for o in storage.list("folder")] == ["folder/a.txt"]
    assert storage.stat("folder/missing.txt") is None
    assert list(storage.list("no-such-folder")) == []


def test_local_storage_rejects_traversal(tmp_path):
    storage = LocalStorage(tmp_path)
    for key in ("../secret", "a/../../b", "a\\b"):
        with pytest.raises(StorageError):
            storage.stat(key)


def test_local_storage_accepts_absolute_paths(tmp_path):
    outside = tmp_path / "elsewhere" / "file.txt"
    outside.parent.mkdir()
    outside.write_bytes(b"x")
    storage = LocalStorage(tmp_path / "root")
    assert storage.stat(str(outside)).size == 1


# ------------------------------------------------------------------------ S3
class _ClientError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


class FakeS3Client:
    """Just enough of the boto3 S3 client interface for S3Storage."""

    def __init__(self, objects):
        self.objects = dict(objects)

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise _ClientError("404")
        return {"ContentLength": len(self.objects[Key]), "ETag": '"etag-1"'}

    def get_object(self, Bucket, Key, Range=None):
        if Key not in self.objects:
            raise _ClientError("NoSuchKey")
        data = self.objects[Key]
        if Range:
            start, end = (int(x) for x in Range.removeprefix("bytes=").split("-"))
            if start >= len(data):
                raise _ClientError("InvalidRange")
            data = data[start:end + 1]
        return {"Body": io.BytesIO(data)}

    def put_object(self, Bucket, Key, Body):
        self.objects[Key] = Body

    def download_fileobj(self, Bucket, Key, fh):
        fh.write(self.objects[Key])

    def generate_presigned_url(self, operation, Params, ExpiresIn):
        return f"https://s3.test/{Params['Bucket']}/{Params['Key']}?expires={ExpiresIn}"

    def get_paginator(self, name):
        client = self

        class Paginator:
            def paginate(self, Bucket, Prefix, Delimiter):
                keys = sorted(k for k in client.objects
                              if k.startswith(Prefix) and Delimiter not in k[len(Prefix):])
                for i in range(0, len(keys), 2):  # tiny pages to exercise pagination
                    yield {"Contents": [{"Key": k, "Size": len(client.objects[k]), "ETag": '"e"'}
                                        for k in keys[i:i + 2]]}
        return Paginator()


@pytest.fixture
def s3():
    objects = {
        "data/GESLA4.1/a": b"# header\n1 2 3\n",
        "data/GESLA4.1/b": b"bbb",
        "data/GESLA4.1/c": b"ccc",
        "data/GESLA4.1/sub/d": b"nested",
        "data/catalog/layers.json": b"{}",
    }
    return S3Storage("bucket", prefix="data/", client=FakeS3Client(objects), presign_expiry_s=600)


def test_s3_stat_and_reads(s3):
    assert s3.stat("GESLA4.1/a").size == 15
    assert s3.stat("GESLA4.1/zzz") is None
    assert s3.read_range("GESLA4.1/a", 0, 8) == b"# header"
    assert s3.read_range("GESLA4.1/b", 100, 10) == b""
    with s3.open("GESLA4.1/a") as fh:
        assert fh.read() == b"# header\n1 2 3\n"


def test_s3_list_is_flat_and_paginated(s3):
    keys = [o.key for o in s3.list("GESLA4.1")]
    assert keys == ["GESLA4.1/a", "GESLA4.1/b", "GESLA4.1/c"]


def test_s3_write_download_and_presign(s3, tmp_path):
    s3.write_bytes("catalog/x.json", b"[]")
    assert s3.read_bytes("catalog/x.json") == b"[]"
    target = tmp_path / "copy"
    s3.download_to("GESLA4.1/b", target)
    assert target.read_bytes() == b"bbb"
    url = s3.download_url("GESLA4.1/a", "a")
    assert url.startswith("https://s3.test/bucket/data/GESLA4.1/a") and "expires=600" in url


def test_s3_rejects_absolute_and_traversal_keys(s3):
    for key in ("/abs/path", "C:/Users/x", "../x"):
        with pytest.raises(StorageError):
            s3.stat(key)
