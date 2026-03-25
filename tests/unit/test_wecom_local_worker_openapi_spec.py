from __future__ import annotations

import json
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
OPENAPI_PATH = REPO_ROOT / "openapi.json"
DOCS_OPENAPI_PATH = REPO_ROOT / "docs" / "public" / "openapi.json"
DOCS_EN_PATH = REPO_ROOT / "docs" / "en" / "dev" / "openapi.md"
DOCS_ZH_PATH = REPO_ROOT / "docs" / "zh" / "dev" / "openapi.md"

SEMI_AUTO_PATHS = [
    "/api/v1/im/wecom/local-worker/semi-auto/state",
    "/api/v1/im/wecom/local-worker/semi-auto/health",
    "/api/v1/im/wecom/local-worker/semi-auto/inbox",
    "/api/v1/im/wecom/local-worker/semi-auto/peek",
    "/api/v1/im/wecom/local-worker/semi-auto/capture",
    "/api/v1/im/wecom/local-worker/semi-auto/pickup",
    "/api/v1/im/wecom/local-worker/semi-auto/draft",
    "/api/v1/im/wecom/local-worker/semi-auto/edit",
    "/api/v1/im/wecom/local-worker/semi-auto/send",
    "/api/v1/im/wecom/local-worker/semi-auto/discard",
]

MAIN_FLOW_EXAMPLES = {
    "/api/v1/im/wecom/local-worker/semi-auto/state": ("get", None),
    "/api/v1/im/wecom/local-worker/semi-auto/inbox": ("post", "default"),
    "/api/v1/im/wecom/local-worker/semi-auto/pickup": ("post", "withTarget"),
    "/api/v1/im/wecom/local-worker/semi-auto/edit": ("post", "default"),
    "/api/v1/im/wecom/local-worker/semi-auto/send": ("post", "default"),
}


class WecomLocalWorkerOpenApiSpecTests(unittest.TestCase):
    def _load(self, path: Path) -> dict:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)

    def test_openapi_files_stay_in_sync(self) -> None:
        self.assertEqual(
            self._load(OPENAPI_PATH),
            self._load(DOCS_OPENAPI_PATH),
        )

    def test_semi_auto_paths_and_examples_exist(self) -> None:
        spec = self._load(OPENAPI_PATH)
        paths = spec["paths"]

        for path in SEMI_AUTO_PATHS:
            self.assertIn(path, paths)

        state_operation = paths["/api/v1/im/wecom/local-worker/semi-auto/state"][
            "get"
        ]
        parameter_names = {parameter["name"] for parameter in state_operation["parameters"]}
        self.assertIn("session_key", parameter_names)
        self.assertIn(
            "examples",
            state_operation["responses"]["200"]["content"]["application/json"],
        )

        for path, (method, example_name) in MAIN_FLOW_EXAMPLES.items():
            operation = paths[path][method]
            self.assertEqual(operation["tags"], ["Open API"])
            self.assertIn(
                "examples",
                operation["responses"]["200"]["content"]["application/json"],
            )
            if example_name is None:
                continue
            request_examples = operation["requestBody"]["content"]["application/json"][
                "examples"
            ]
            self.assertIn(example_name, request_examples)

    def test_semi_auto_shared_schemas_exist(self) -> None:
        spec = self._load(OPENAPI_PATH)
        schemas = spec["components"]["schemas"]

        for schema_name in [
            "SemiAutoState",
            "SemiAutoPendingDraft",
            "SemiAutoSessionDurability",
            "SemiAutoSuccessResponse",
            "SemiAutoErrorResponse",
            "SemiAutoError",
        ]:
            self.assertIn(schema_name, schemas)

        state_properties = schemas["SemiAutoState"]["properties"]
        self.assertIn("umo", state_properties)
        self.assertIn("persona_id", state_properties)
        self.assertIn("persona_source", state_properties)
        self.assertIn("provider", state_properties)
        self.assertIn("ownership", state_properties)
        self.assertIn("audit_trail", state_properties)
        self.assertIn("durability", state_properties)
        durability_properties = schemas["SemiAutoSessionDurability"]["properties"]
        self.assertIn("expired", durability_properties)
        self.assertIn("expired_at", durability_properties)
        self.assertIn("conversation_id", durability_properties)
        self.assertEqual(
            state_properties["durability"],
            {"$ref": "#/components/schemas/SemiAutoSessionDurability"},
        )
        self.assertIn(
            "session_expired",
            schemas["SemiAutoError"]["properties"]["code"]["enum"],
        )

        session_request_properties = schemas["SemiAutoSessionRequest"]["properties"]
        self.assertIn("operator_id", session_request_properties)

    def test_openapi_markdown_docs_cover_aiworker_umo_and_persona_state(self) -> None:
        en_doc = DOCS_EN_PATH.read_text(encoding="utf-8")
        zh_doc = DOCS_ZH_PATH.read_text(encoding="utf-8")

        for content in (en_doc, zh_doc):
            self.assertIn("data.state.umo", content)
            self.assertIn("persona_id", content)
            self.assertIn("persona_source", content)
            self.assertIn("wecom_aiworker:FriendMessage", content)
