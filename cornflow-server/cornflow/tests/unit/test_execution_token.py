"""
Unit tests for the execution token: the token cornflow gives to the orchestrator
(Pulse) for the job of each launch, instead of the service user's password.

It is signed for the service user and carries the "execution" purpose, so it is
only accepted on the endpoints the job uses, and only for the ids of its
execution, its instance and (for a case data check) its case.
"""

# Import from libraries
import json
from unittest.mock import patch

from flask import current_app

# Import from internal modules
from cornflow.models import CaseModel, ExecutionModel, InstanceModel, UserModel
from cornflow.shared import db
from cornflow.shared.authentication import Auth
from cornflow.shared.const import (
    EXEC_STATE_QUEUED,
    EXEC_STATE_RUNNING,
    PULSE_BACKEND,
    SERVICE_ROLE,
    TOKEN_PURPOSE_EXECUTION,
)
from cornflow.tests.base_test_execution import TestExecutionsDetailEndpointMock
from cornflow.tests.const import (
    CASE_PATH,
    CASE_URL,
    DAG_URL,
    DEPLOYED_DAG_URL,
    EXECUTION_URL,
    EXECUTION_URL_NORUN,
    INSTANCE_PATH,
    INSTANCE_URL,
)

SERVICE_USERNAME = f"testuser{SERVICE_ROLE}"


class TestExecutionToken(TestExecutionsDetailEndpointMock):
    def setUp(self):
        super().setUp()
        self.create_service_user()
        current_app.config["CORNFLOW_SERVICE_USER"] = SERVICE_USERNAME
        self.execution_id = self.create_new_row(
            EXECUTION_URL_NORUN, self.model, self.payload
        )
        self.other_execution_id = self.create_new_row(
            EXECUTION_URL_NORUN, self.model, self.payload
        )
        with open(INSTANCE_PATH) as f:
            self.other_instance_id = self.create_new_row(
                INSTANCE_URL, InstanceModel, json.load(f)
            )

    def execution_token(self, execution_id=None, case_id=None):
        execution = ExecutionModel.query.get(execution_id or self.execution_id)
        return Auth.generate_execution_token(execution, case_id=case_id)

    def request(self, method, url, token, payload=None):
        return getattr(self.client, method)(
            url,
            data=None if payload is None else json.dumps(payload),
            follow_redirects=True,
            headers=self.get_header_with_auth(token),
        )

    def assert_refused(self, response):
        self.assertEqual(403, response.status_code)
        self.assertEqual("purpose_token", response.json.get("error_code"))

    def test_token_claims(self):
        execution = ExecutionModel.query.get(self.execution_id)
        claims = Auth().decode_token(self.execution_token(case_id=7))
        self.assertEqual(SERVICE_USERNAME, claims["sub"])
        self.assertEqual(TOKEN_PURPOSE_EXECUTION, claims["purpose"])
        self.assertEqual(str(execution.id), claims["eid"])
        self.assertEqual(str(execution.instance_id), claims["iid"])
        self.assertEqual("7", claims["cid"])
        # Default lifetime: 24 hours
        self.assertEqual(24 * 3600, claims["exp"] - claims["iat"])

    def test_no_token_without_service_user(self):
        current_app.config["CORNFLOW_SERVICE_USER"] = "no_such_user"
        self.assertIsNone(self.execution_token())

    def test_read_and_write_own_execution(self):
        token = self.execution_token()
        response = self.request("get", f"{DAG_URL}{self.execution_id}/", token)
        self.assertEqual(200, response.status_code)
        # The data of the execution: "id" is the one of its instance
        execution = ExecutionModel.query.get(self.execution_id)
        self.assertEqual(execution.instance_id, response.json["id"])

        response = self.request(
            "put", f"{DAG_URL}{self.execution_id}/", token, dict(log_text="solved")
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual("solved", ExecutionModel.query.get(self.execution_id).log_text)

        response = self.request(
            "put",
            f"{EXECUTION_URL}{self.execution_id}/status/",
            token,
            dict(status=EXEC_STATE_RUNNING),
        )
        self.assertEqual(200, response.status_code)

    def test_other_execution_refused(self):
        token = self.execution_token()
        other = f"{DAG_URL}{self.other_execution_id}/"
        self.assert_refused(self.request("get", other, token))
        self.assert_refused(self.request("put", other, token, dict(log_text="x")))
        self.assert_refused(
            self.request(
                "put",
                f"{EXECUTION_URL}{self.other_execution_id}/status/",
                token,
                dict(status=EXEC_STATE_RUNNING),
            )
        )
        self.assertIsNone(ExecutionModel.query.get(self.other_execution_id).log_text)

    def test_instance_checks_only_of_its_instance(self):
        token = self.execution_token()
        instance_id = ExecutionModel.query.get(self.execution_id).instance_id
        response = self.request(
            "put", f"{DAG_URL}instance/{instance_id}/", token, dict(checks={})
        )
        self.assertEqual(200, response.status_code)
        self.assert_refused(
            self.request(
                "put",
                f"{DAG_URL}instance/{self.other_instance_id}/",
                token,
                dict(checks={}),
            )
        )

    def test_case_checks_only_with_its_case(self):
        with open(CASE_PATH) as f:
            case_id = self.create_new_row(CASE_URL, CaseModel, json.load(f))
        url = f"{DAG_URL}case/{case_id}/"
        # A token without case (a launch that is not a case data check)
        self.assert_refused(
            self.request("put", url, self.execution_token(), dict(checks={}))
        )
        # A token of another case
        self.assert_refused(
            self.request(
                "put", url, self.execution_token(case_id=case_id + 1), dict(checks={})
            )
        )
        response = self.request(
            "put", url, self.execution_token(case_id=case_id), dict(checks={})
        )
        self.assertEqual(200, response.status_code)

    def test_other_endpoints_refused(self):
        token = self.execution_token()
        self.assert_refused(self.request("get", EXECUTION_URL, token))
        self.assert_refused(
            self.request("get", f"{EXECUTION_URL}{self.execution_id}/", token)
        )
        self.assert_refused(self.request("get", INSTANCE_URL, token))
        self.assert_refused(self.request("get", DEPLOYED_DAG_URL, token))

    def test_expired_token(self):
        current_app.config["EXECUTION_TOKEN_DURATION_HOURS"] = -1
        token = self.execution_token()
        response = self.request("get", f"{DAG_URL}{self.execution_id}/", token)
        self.assertEqual(401, response.status_code)

    def test_revoked_with_the_service_user_sessions(self):
        token = self.execution_token()
        user = UserModel.get_one_user_by_username(SERVICE_USERNAME)
        user.token_version = (user.token_version or 0) + 1
        db.session.commit()
        response = self.request("get", f"{DAG_URL}{self.execution_id}/", token)
        self.assertEqual(401, response.status_code)


class TestExecutionTokenSentToPulse(TestExecutionsDetailEndpointMock):
    """Creating or relaunching an execution with Pulse sends it the token."""

    def setUp(self):
        super().setUp()
        current_app.config["CORNFLOW_BACKEND"] = PULSE_BACKEND
        self.create_service_user()
        current_app.config["CORNFLOW_SERVICE_USER"] = SERVICE_USERNAME

    @staticmethod
    def patch_pulse(pulse_class):
        pulse_client = pulse_class.from_config.return_value
        pulse_client.is_alive.return_value = True
        pulse_client.get_workflow_info.return_value.json.return_value = {}
        pulse_client.run_workflow.return_value.json.return_value = {
            "run_id": "pulse-run-1"
        }
        return pulse_client

    def assert_token_of(self, pulse_client, execution_id):
        _, kwargs = pulse_client.run_workflow.call_args
        claims = Auth().decode_token(kwargs["execution_token"])
        self.assertEqual(TOKEN_PURPOSE_EXECUTION, claims["purpose"])
        self.assertEqual(execution_id, claims["eid"])

    @patch("cornflow.endpoints.execution.Pulse")
    def test_create_execution(self, pulse_class):
        pulse_client = self.patch_pulse(pulse_class)
        response = self.client.post(
            EXECUTION_URL,
            data=json.dumps(self.payload),
            follow_redirects=True,
            headers=self.get_header_with_auth(self.token),
        )
        self.assertEqual(201, response.status_code)
        execution = ExecutionModel.query.get(response.json["id"])
        self.assertEqual(EXEC_STATE_QUEUED, execution.state)
        self.assert_token_of(pulse_client, execution.id)

    @patch("cornflow.endpoints.execution.Pulse")
    def test_relaunch_execution(self, pulse_class):
        pulse_client = self.patch_pulse(pulse_class)
        idx = self.create_new_row(EXECUTION_URL_NORUN, self.model, self.payload)
        response = self.client.post(
            f"{EXECUTION_URL}{idx}/relaunch/",
            data=json.dumps({"config": self.payload["config"]}),
            follow_redirects=True,
            headers=self.get_header_with_auth(self.token),
        )
        self.assertEqual(201, response.status_code)
        self.assert_token_of(pulse_client, idx)
