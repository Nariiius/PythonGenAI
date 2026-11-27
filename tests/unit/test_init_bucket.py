from botocore.exceptions import ClientError

from scripts.init_bucket import ensure_bucket


class S3Stub:
    def __init__(self, *, exists: bool = False):
        self.exists = exists
        self.created = []

    def head_bucket(self, *, Bucket):
        if self.exists:
            return {}
        raise ClientError(
            {"Error": {"Code": "404"}, "ResponseMetadata": {"HTTPStatusCode": 404}},
            "HeadBucket",
        )

    def create_bucket(self, *, Bucket):
        self.created.append(Bucket)
        self.exists = True
        return {}


def test_bucket_initialization_creates_missing_bucket():
    client = S3Stub()
    ensure_bucket(client, "private-docs", attempts=1)
    assert client.created == ["private-docs"]


def test_bucket_initialization_is_idempotent():
    client = S3Stub(exists=True)
    ensure_bucket(client, "private-docs", attempts=1)
    assert client.created == []
