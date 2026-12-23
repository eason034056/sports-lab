"""CloudFront subdirectory index.html rewrite checks for SportsLabProd.

S3 origin access control plus default_root_object only rewrites `/`. These
checks require a viewer-request CloudFront Function on the site behavior so
`/picks` and `/picks/` resolve to `/picks/index.html`. The tests synthesize
the stack and execute the function code with Node. They do not call AWS.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from aws_cdk import assertions

DATA_PATHS = (
    "/data/v1/public/latest/*",
    "/data/v1/public/slates/*",
    "/data/v1/public/games/*",
    "/data/v1/*",
)
REWRITE_CASES = (
    ("/", "/index.html"),
    ("/picks", "/picks/index.html"),
    ("/picks/", "/picks/index.html"),
    ("/method", "/method/index.html"),
    ("/method/", "/method/index.html"),
    ("/slip", "/slip/index.html"),
    ("/slip/", "/slip/index.html"),
    ("/event", "/event/index.html"),
    ("/event/", "/event/index.html"),
    ("/v1.0/picks", "/v1.0/picks/index.html"),
)
UNCHANGED_URIS = (
    "/_next/static/app.js",
    "/favicon.ico",
    "/robots.txt",
)


def synthesize() -> assertions.Template:
    """Synthesize the production stack and return its CloudFormation template."""
    from infra.stack import create_app

    app = create_app()
    stack = app.node.find_child("SportsLabProd")
    return assertions.Template.from_stack(stack)


@pytest.fixture(scope="module")
def template() -> assertions.Template:
    """Template shared by the subdirectory rewrite checks."""
    return synthesize()


def resources(template: assertions.Template) -> dict[str, Any]:
    """Return the template Resources map."""
    return template.to_json()["Resources"]


def of_type(res: dict[str, Any], type_name: str) -> dict[str, Any]:
    """Return resources of one CloudFormation type, keyed by logical id."""
    return {key: value for key, value in res.items() if value["Type"] == type_name}


def distribution_config(res: dict[str, Any]) -> dict[str, Any]:
    """Return the only CloudFront distribution config."""
    distributions = list(of_type(res, "AWS::CloudFront::Distribution").values())
    assert len(distributions) == 1
    return distributions[0]["Properties"]["DistributionConfig"]


def rewrite_function(res: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Return the only CloudFront Function logical id and resource."""
    functions = of_type(res, "AWS::CloudFront::Function")
    assert len(functions) == 1
    return next(iter(functions.items()))


def function_code_from_stack() -> str:
    """Return the CloudFront Function source that stack.py publishes."""
    function_id, resource = rewrite_function(resources(synthesize()))
    code = resource["Properties"]["FunctionCode"]
    assert isinstance(code, str) and code.strip()
    stack_source = Path(__file__).resolve().parents[1] / "src" / "infra" / "stack.py"
    stack_text = stack_source.read_text(encoding="utf-8")
    assert "function handler" in stack_text
    assert "function handler" in code
    assert function_id
    return code


def run_handler(code: str, uri: str) -> str:
    """Execute the CloudFront viewer-request handler in Node and return the URI."""
    script = (
        f"{code}\n"
        "const event = { request: { uri: "
        f"{json.dumps(uri)}"
        " } };\n"
        "const result = handler(event);\n"
        "process.stdout.write(String(result.uri));\n"
    )
    completed = subprocess.run(
        ["node", "-e", script],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout


def test_cloudfront_function_uses_js_2_0_and_auto_publish(
    template: assertions.Template,
) -> None:
    """The rewrite function uses CloudFront JS 2.0 and publishes automatically."""
    _function_id, resource = rewrite_function(resources(template))
    props = resource["Properties"]
    assert props["FunctionConfig"]["Runtime"] == "cloudfront-js-2.0"
    assert props["AutoPublish"] is True


def test_default_behavior_attaches_viewer_request_rewrite(
    template: assertions.Template,
) -> None:
    """The site default behavior runs the rewrite function on viewer-request."""
    res = resources(template)
    function_id, _resource = rewrite_function(res)
    default = distribution_config(res)["DefaultCacheBehavior"]
    associations = default.get("FunctionAssociations") or []
    viewer = [item for item in associations if item.get("EventType") == "viewer-request"]
    assert len(viewer) == 1
    assert function_id in json.dumps(viewer[0]["FunctionARN"])


def test_data_behaviors_do_not_attach_rewrite_function(
    template: assertions.Template,
) -> None:
    """JSON /data/v1 behaviors keep their original URIs and skip the site rewrite."""
    res = resources(template)
    function_id, _resource = rewrite_function(res)
    behaviors = distribution_config(res)["CacheBehaviors"]
    patterns = {item["PathPattern"] for item in behaviors}
    assert set(DATA_PATHS) <= patterns
    for behavior in behaviors:
        rendered = json.dumps(behavior.get("FunctionAssociations") or [])
        assert function_id not in rendered
        assert "viewer-request" not in rendered


@pytest.mark.parametrize(("uri", "expected"), REWRITE_CASES)
def test_handler_rewrites_directory_uris(uri: str, expected: str) -> None:
    """Directory URIs, with or without a trailing slash, resolve to index.html."""
    code = function_code_from_stack()
    assert run_handler(code, uri) == expected


@pytest.mark.parametrize("uri", UNCHANGED_URIS)
def test_handler_leaves_file_uris_untouched(uri: str) -> None:
    """URIs whose last path segment has a file extension stay unchanged."""
    code = function_code_from_stack()
    assert run_handler(code, uri) == uri
