from app.infra.embeddings import HashingEmbedder
from app.infra.objects import LocalObjectStore, S3ObjectStore
from app.services import build_services


def test_services_build_private_local_object_and_offline_embedding_adapters(settings):
    services = build_services(settings)
    assert isinstance(services.objects, LocalObjectStore)
    assert isinstance(services.embedder, HashingEmbedder)
    assert len(services.extras["document_key"]) == 32
    assert services.settings.documents_dir.exists()


def test_services_select_internal_s3_adapter_from_settings(settings):
    settings.object_store = "s3"
    settings.s3_bucket = "private-documents"
    services = build_services(settings)
    assert isinstance(services.objects, S3ObjectStore)
    assert services.objects.bucket == "private-documents"
