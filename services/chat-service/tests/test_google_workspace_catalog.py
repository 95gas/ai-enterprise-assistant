from src.tools.workspace_catalog import workspace_catalog


def test_workspace_catalog_keeps_complete_schema_and_description():
    long_description = "Search for files. " + ("description " * 40)
    long_schema_description = "schema detail " * 250
    schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "required_field_near_schema_end": {
                "type": "string",
                "description": long_schema_description,
            },
        },
        "required": ["query", "required_field_near_schema_end"],
    }
    tools = [
        {
            "name": "drive_search",
            "description": long_description,
            "input_schema": schema,
        }
    ]

    catalog = workspace_catalog(tools)

    assert long_description in catalog
    assert long_schema_description in catalog
    assert '"required":["query","required_field_near_schema_end"]' in catalog


def test_workspace_catalog_order_is_deterministic():
    tools = [
        {"name": "z_tool", "description": "Last", "input_schema": {}},
        {"name": "a_tool", "description": "First", "input_schema": {}},
    ]

    catalog = workspace_catalog(tools)

    assert catalog.index("a_tool") < catalog.index("z_tool")
