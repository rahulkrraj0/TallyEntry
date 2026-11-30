def test_database_backup_and_restore_are_platform_admin_only(api):
    backup = api.get("/billing/admin/database/backup")
    assert backup.status_code == 403

    restore = api.post(
        "/billing/admin/database/restore",
        data={"database_name": "tallyentry_restore_test"},
        files={"file": ("backup.dump", b"not a database archive", "application/octet-stream")},
    )
    assert restore.status_code == 403


def test_database_backup_requires_postgresql_after_admin_check(api):
    from app.core.config import get_settings

    settings = get_settings()
    previous_admin_emails = settings.platform_admin_emails
    settings.platform_admin_emails = [api.get("/auth/me").json()["user"]["email"]]
    try:
        response = api.get("/billing/admin/database/backup")
        assert response.status_code == 503
        assert "PostgreSQL" in response.json()["detail"]
    finally:
        settings.platform_admin_emails = previous_admin_emails


def test_platform_admin_can_download_backup_from_admin_endpoint(api, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    from app.core.config import get_settings
    from app.domains.database_admin import router as database_admin

    settings = get_settings()
    previous_admin_emails = settings.platform_admin_emails
    settings.platform_admin_emails = [api.get("/auth/me").json()["user"]["email"]]
    original_new_dump_path = database_admin._new_dump_path
    paths = []

    def make_dump_path():
        path = original_new_dump_path()
        paths.append(path)
        return path

    def write_backup(arguments, database):
        assert database == "test"
        assert "--exclude-table-data=public.documents" in arguments
        Path(arguments[arguments.index("--file") + 1]).write_bytes(b"test-backup")
        return ""

    monkeypatch.setattr(database_admin, "_postgres_url", lambda: SimpleNamespace(database="test"))
    monkeypatch.setattr(database_admin, "_new_dump_path", make_dump_path)
    monkeypatch.setattr(database_admin, "_run_postgres_tool", write_backup)
    monkeypatch.setattr(database_admin, "_check_archive", lambda _: None)
    try:
        response = api.get("/billing/admin/database/backup")

        assert response.status_code == 200
        assert response.content == b"test-backup"
        assert len(paths) == 1
    finally:
        for path in paths:
            path.unlink(missing_ok=True)
        settings.platform_admin_emails = previous_admin_emails


def test_platform_admin_can_restore_upload_via_admin_endpoint(api, monkeypatch, tmp_path):
    from pathlib import Path
    from app.core.config import get_settings
    from app.domains.database_admin import router as database_admin

    settings = get_settings()
    previous_admin_emails = settings.platform_admin_emails
    settings.platform_admin_emails = [api.get("/auth/me").json()["user"]["email"]]
    original_new_dump_path = database_admin._new_dump_path
    paths = []
    created_databases = []
    restore_commands = []

    def make_dump_path():
        path = tmp_path / "restore.dump"
        path.touch()
        paths.append(path)
        return path

    async def create_database(name):
        created_databases.append(name)

    def check_uploaded_archive(path):
        assert path.read_bytes() == b"test-backup"

    def restore_archive(arguments, database):
        restore_commands.append((arguments, database))
        return ""

    monkeypatch.setattr(database_admin, "_new_dump_path", make_dump_path)
    monkeypatch.setattr(database_admin, "_check_archive", check_uploaded_archive)
    monkeypatch.setattr(database_admin, "_create_restore_database", create_database)
    monkeypatch.setattr(database_admin, "_run_postgres_tool", restore_archive)
    try:
        response = api.post(
            "/billing/admin/database/restore",
            data={"database_name": "tallyentry_restore_api_test"},
            files={"file": ("backup.dump", b"test-backup", "application/octet-stream")},
        )

        assert response.status_code == 200, response.text
        assert response.json()["database_name"] == "tallyentry_restore_api_test"
        assert created_databases == ["tallyentry_restore_api_test"]
        assert len(restore_commands) == 1
        assert "--exit-on-error" in restore_commands[0][0]
        assert restore_commands[0][1] == "tallyentry_restore_api_test"
        assert not paths[0].exists()
    finally:
        settings.platform_admin_emails = previous_admin_emails


def test_document_data_archive_entries_are_detected_but_schema_is_allowed():
    from app.domains.database_admin.router import _DOCUMENT_TABLE_DATA_ENTRY

    assert _DOCUMENT_TABLE_DATA_ENTRY.search("; 0 16819 TABLE DATA public documents tallyentry")
    assert not _DOCUMENT_TABLE_DATA_ENTRY.search("; 1259 16819 TABLE public documents tallyentry")
    assert not _DOCUMENT_TABLE_DATA_ENTRY.search("; 0 16819 TABLE DATA public bank_imports tallyentry")


def test_restore_upload_writes_to_precreated_private_temp_file(tmp_path):
    import asyncio
    from io import BytesIO

    from fastapi import UploadFile

    from app.domains.database_admin.router import _write_upload

    destination = tmp_path / "restore.dump"
    destination.touch()
    upload = UploadFile(filename="backup.dump", file=BytesIO(b"archive-bytes"))

    asyncio.run(_write_upload(upload, destination))

    assert destination.read_bytes() == b"archive-bytes"
