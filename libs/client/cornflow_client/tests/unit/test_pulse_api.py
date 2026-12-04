"""
Unit tests of the Pulse client: the launch request (run_workflow).
"""

import unittest
from unittest.mock import patch

from cornflow_client.pulse.api import EXECUTION_TOKEN_HEADER, Pulse


class TestPulseRunWorkflow(unittest.TestCase):
    def setUp(self):
        self.pulse = Pulse("http://pulse:8001/", token="shared-token")

    @patch("cornflow_client.pulse.api.requests.request")
    def launch(self, request, **kwargs):
        request.return_value.status_code = 201
        self.pulse.run_workflow("exec-1", workflow_name="my_app", **kwargs)
        request.assert_called_once()
        return request.call_args.kwargs

    def test_launch_request(self):
        call = self.launch(checks_and_kpis_only=True, case_id=3)
        self.assertEqual("POST", call["method"])
        self.assertEqual("http://pulse:8001/pulse/instances", call["url"])
        self.assertEqual(
            dict(
                schema_id="my_app",
                cornflow_execution_id="exec-1",
                checks_and_kpis_only=True,
                case_id=3,
            ),
            call["json"],
        )
        self.assertEqual("Bearer shared-token", call["headers"]["Authorization"])

    def test_execution_token_in_header(self):
        call = self.launch(execution_token="exec-token")
        self.assertEqual("exec-token", call["headers"][EXECUTION_TOKEN_HEADER])
        # Never in the body: a Pulse that does not know it would refuse the field
        self.assertNotIn("execution_token", call["json"])

    def test_no_execution_token(self):
        call = self.launch()
        self.assertNotIn(EXECUTION_TOKEN_HEADER, call["headers"])
