import asyncio
import base64

import pytest

import app as main


@pytest.fixture
def mounted_workspace(tmp_path, monkeypatch):
    root = tmp_path / "mounted"
    grant = root / "Projects"
    grant.mkdir(parents=True)
    (grant / "notes.txt").write_text("local workspace", encoding="utf-8")
    monkeypatch.setattr(main, "HOST_ROOT", root)
    monkeypatch.setenv("FILESYSTEM_HOST_PREFIX", r"C:\Users\person\Documents")
    return grant


def test_agent_maps_grants_into_the_mounted_root(mounted_workspace):
    result = asyncio.run(
        main._dispatch(
            "workspace/read",
            {
                "paths": [r"C:\Users\person\Documents\Projects"],
                "path": "/workspace/grant-0/notes.txt",
            },
        )
    )

    assert base64.b64decode(result["content_base64"]) == b"local workspace"


def test_agent_rejects_paths_outside_the_mounted_or_granted_root(mounted_workspace):
    with pytest.raises(PermissionError, match="outside the mounted host root"):
        main._physical_host_path(r"C:\Users\person\Desktop\secret.txt")

    with pytest.raises(PermissionError, match="outside the allowed"):
        asyncio.run(
            main._dispatch(
                "workspace/read",
                {
                    "paths": [r"C:\Users\person\Documents\Projects"],
                    "path": "/workspace/grant-0/../secret.txt",
                },
            )
        )


def test_folder_picker_lists_only_paths_beneath_the_mounted_root(mounted_workspace):
    root_listing = main._browse_directory()
    assert root_listing["path"] == r"C:\Users\person\Documents"
    assert root_listing["parent"] is None
    assert [entry["name"] for entry in root_listing["entries"]] == ["Projects"]

    project_listing = main._browse_directory(
        r"C:\Users\person\Documents\Projects"
    )
    assert project_listing["parent"] == r"C:\Users\person\Documents"
    assert project_listing["entries"] == [
        {
            "name": "notes.txt",
            "path": r"C:\Users\person\Documents\Projects\notes.txt",
            "is_dir": False,
            "size": len("local workspace"),
        }
    ]


def test_folder_picker_rejects_paths_outside_the_mounted_root(mounted_workspace):
    with pytest.raises(PermissionError, match="outside the mounted root"):
        main._browse_directory(r"C:\Users\person\Desktop")


def test_agent_rejects_files_above_the_transfer_limit(mounted_workspace, monkeypatch):
    monkeypatch.setattr(main, "MAX_CONTENT_BYTES", 3)
    with pytest.raises(ValueError, match="too large"):
        asyncio.run(
            main._dispatch(
                "workspace/read",
                {
                    "paths": [r"C:\Users\person\Documents\Projects"],
                    "path": "/workspace/grant-0/notes.txt",
                },
            )
        )


def test_agent_requires_approval_for_mutations(mounted_workspace):
    payload = {
        "paths": [r"C:\Users\person\Documents\Projects"],
        "path": "/workspace/grant-0/new.txt",
        "content_base64": base64.b64encode(b"changed").decode("ascii"),
        "approved": False,
    }
    with pytest.raises(PermissionError, match="explicit chat approval"):
        asyncio.run(main._dispatch("workspace/write", payload))
    assert not (mounted_workspace / "new.txt").exists()

    payload["approved"] = True
    assert asyncio.run(main._dispatch("workspace/write", payload)) == {"written": True}
    assert (mounted_workspace / "new.txt").read_text(encoding="utf-8") == "changed"
