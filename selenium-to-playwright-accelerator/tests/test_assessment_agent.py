from migration_state import Classification, TestCase


def test_migration_case_schema() -> None:
    case = TestCase(id='login', description='login', selenium_code='driver.get(url)', classification=Classification.MIGRATE)
    assert case.classification is Classification.MIGRATE
