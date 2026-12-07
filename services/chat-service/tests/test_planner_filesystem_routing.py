from src.agents.local_filesystem_routing import should_force_local_filesystem


def test_explicit_italian_local_folder_search_forces_filesystem_task():
    query = "riprova cercando nella cartella a cui hai accesso"

    assert should_force_local_filesystem(query, ["filesystem", "code"], [])


def test_explicit_english_local_file_search_forces_filesystem_task():
    assert should_force_local_filesystem(
        "Please search the local folder for the project README.",
        ["filesystem"],
        [],
    )


def test_local_file_search_does_not_force_filesystem_when_unavailable():
    query = "Search the folder on my computer"

    assert not should_force_local_filesystem(query, ["code"], [])


def test_non_filesystem_question_does_not_force_filesystem():
    query = "What is a folder?"

    assert not should_force_local_filesystem(query, ["filesystem"], [])


def test_existing_filesystem_task_is_not_duplicated():
    assert not should_force_local_filesystem(
        "Search the project folder", ["filesystem"], ["filesystem"]
    )
