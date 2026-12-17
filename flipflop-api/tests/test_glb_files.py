from app.services.glb_files import glb_file_available


def test_local_model_counts_when_the_glb_file_exists(tmp_path):
    (tmp_path / "model.glb").write_bytes(b"glTF")
    assert glb_file_available("http://127.0.0.1:4311/api/3d-media/model.glb", tmp_path) is True


def test_local_model_does_not_count_when_the_file_is_missing(tmp_path):
    assert glb_file_available("http://127.0.0.1:4311/api/3d-media/gone.glb", tmp_path) is False


def test_local_ref_must_be_a_glb(tmp_path):
    (tmp_path / "preview.png").write_bytes(b"png")
    assert glb_file_available("http://127.0.0.1:4311/api/3d-media/preview.png", tmp_path) is False


def test_remote_model_is_trusted_and_empty_refs_are_not():
    assert glb_file_available("https://assets.example.com/model.glb") is True
    assert glb_file_available(None) is False
    assert glb_file_available("") is False
    assert glb_file_available("not-a-url") is False
