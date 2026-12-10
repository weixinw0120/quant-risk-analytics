from importlib.resources import files


def test_schema_sql_is_packaged():
    text = files("qra").joinpath("schema.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE" in text
