from pathlib import Path

import pytest

from forge.errors import TemplateError
from forge.planner.schema import Plan, Step, StepStatus
from forge.planner.templates import render_templates
from forge.planner.results import TRUNCATED, json_size, trim_result


def test_recursive_templates_preserve_value_types(tmp_path: Path) -> None:
    plan = Plan(
        "plan_test", "Build it", tmp_path,
        [Step("s1", "read", tool="status", status=StepStatus.DONE,
              result={"stdout": "hello", "items": [7, True], "empty": None})],
        facts={"enabled": True, "data": {"x": 2}},
    )
    rendered = render_templates(
        {
            "path": "{{workspace}}/app.py",
            "goal": "{{goal}}",
            "values": ["{{steps.s1.result.items.0}}", "{{facts.enabled}}", "{{facts.data}}"],
            "embedded": "value={{steps.s1.result.items.1}}",
            "null": "{{steps.s1.result.empty}}",
            "literal": r"\{{ facts.x }}",
        },
        plan,
    )
    assert rendered == {
        "path": f"{tmp_path}/app.py", "goal": "Build it",
        "values": [7, True, {"x": 2}], "embedded": "value=true",
        "null": None, "literal": "{{ facts.x }}",
    }
    rendered["values"][2]["x"] = 8
    assert plan.facts["data"] == {"x": 2}


@pytest.mark.parametrize("text", ["{{facts.missing}}", "{{steps.s9.result}}", "{{unknown}}", "{{facts.x.y}}"])
def test_missing_template_key_raises(tmp_path: Path, text: str) -> None:
    plan = Plan("plan_test", "goal", tmp_path, [Step("s1", "status", tool="status")], facts={"x": 1})
    with pytest.raises(TemplateError, match="Missing template key"):
        render_templates(text, plan)


def test_replacement_text_is_not_rendered_twice(tmp_path: Path) -> None:
    plan = Plan("plan_test", "goal", tmp_path, [Step("s1", "status", tool="status")],
                facts={"source": "{{facts.not_defined}}"})
    assert render_templates("{{facts.source}}", plan) == "{{facts.not_defined}}"


@pytest.mark.parametrize("limit", [1, 2, 10, 32, 200, 4000])
def test_trim_result_respects_json_character_cap(limit: int) -> None:
    value = {"stdout": "\n\"abc" * 2000, "stderr": "x" * 10000, "exit_code": 0, "nested": [1, 2]}
    trimmed = trim_result(value, limit)
    assert json_size(trimmed) <= limit
    if limit >= 200:
        assert isinstance(trimmed, dict)
        assert trimmed["exit_code"] == 0
        assert TRUNCATED in str(trimmed)


def test_trim_preserves_small_results_and_array_shape() -> None:
    small = {"value": [1, True, None]}
    assert trim_result(small, 100) == small
    assert trim_result(small, 100) is not small
    result = trim_result([1, 2, "a" * 1000], 50)
    assert isinstance(result, list) and result[:2] == [1, 2]
    assert result[-1] == TRUNCATED
