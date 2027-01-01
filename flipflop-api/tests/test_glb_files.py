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


def test_relative_media_ref_is_available_when_file_exists(tmp_path):
    (tmp_path / "model.glb").write_bytes(b"glTF")
    assert glb_file_available("/api/3d-media/model.glb", tmp_path) is True
    assert glb_file_available("/api/3d-media/gone.glb", tmp_path) is False


def test_relative_upload_ref_resolves_under_the_uploads_root(tmp_path, monkeypatch):
    import app.services.glb_files as glb_files
    (tmp_path / "3d-assets" / "cpu").mkdir(parents=True)
    (tmp_path / "3d-assets" / "cpu" / "a.glb").write_bytes(b"glTF")
    monkeypatch.setattr(glb_files, "UPLOADS_ROOT", tmp_path)
    assert glb_files.glb_file_available("/api/uploads/3d-assets/cpu/a.glb") is True
    assert glb_files.glb_file_available("/api/uploads/3d-assets/cpu/missing.glb") is False
    assert glb_files.glb_file_available("/api/uploads/../secret.glb") is False
    assert glb_files.glb_file_available("relative/without/slash.glb") is False
