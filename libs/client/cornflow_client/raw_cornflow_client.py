""" """

import logging as log
import re
from datetime import datetime
from functools import wraps
from urllib.parse import quote, urljoin

import requests

# Raised when the server refuses to renew an interactive session (the refresh
# token answers 401): the session was closed and only a new login helps.
SESSION_CLOSED_MESSAGE = (
    "The session has been closed (inactivity or maximum session length). "
    "Log in again; for unattended processes use a personal API key "
    "(set_api_key, or CORNFLOW_SERVICE_API_KEY in Airflow)."
)


def _is_expired_token(response) -> bool:
    """
    Whether a response says the access token has expired and the call is worth
    retrying after renewing the session.

    A current server answers 401. Older ones answered 400 with the expiry
    message, so that is accepted too: otherwise a script talking to a server
    that has not been updated would fail instead of renewing.

    :param response: the requests response to inspect
    :rtype: bool
    """
    status = getattr(response, "status_code", None)
    if status == 401:
        return True
    if status != 400:
        return False
    try:
        body = response.json()
    except Exception:
        return False
    if not isinstance(body, dict):
        return False
    return "expired" in str(body.get("error", "")).lower()


class RawCornFlow(object):
    """
    Base class to access cornflow-server
    """

    def __init__(self, url, token=None):
        self.url = url
        self.token = token
        # Refresh token from an interactive login (None when authenticating
        # with an API key). Used by refresh() to renew the short-lived access
        # token; long-running automation should prefer a personal API key.
        self.refresh_token = None

    def ask_token(func):
        @wraps(func)
        def wrapper(self, *args, **kwargs):
            if not self.token:
                raise CornFlowApiError("Need to login first!")
            response = func(self, *args, **kwargs)
            # Interactive sessions use a short-lived access token: when it has
            # expired, renew it once with the stored refresh token and retry
            # the call transparently, so long-running scripts keep working.
            # API-key sessions have no refresh token and are returned as-is.
            if self.refresh_token and _is_expired_token(response):
                refresh_response = self.refresh()
                if refresh_response.status_code == 200:
                    response = func(self, *args, **kwargs)
                elif refresh_response.status_code == 401:
                    # The server refused the refresh token: the session was
                    # closed (inactivity, maximum length or revocation), so
                    # retrying cannot help. Any other failure (429, 5xx...)
                    # keeps returning the original response.
                    raise CornFlowApiError(SESSION_CLOSED_MESSAGE)
            return response

        return wrapper

    def log_call(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            result = func(*args, **kwargs)
            log.debug(result.json())
            return result

        return wrapper

    def prepare_encoding(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            encoding = kwargs.get("encoding", "br")
            if encoding not in [
                "gzip",
                "compress",
                "deflate",
                "br",
                "identity",
            ]:
                encoding = "br"
            kwargs["encoding"] = encoding
            result = func(*args, **kwargs)
            return result

        return wrapper

    # def expect_201(func):
    #     return partial(expect_status, status=201)
    #
    # def expect_200(func):
    #     return partial(expect_status, status=200)

    def api_for_id(
        self,
        api,
        id=None,
        method="GET",
        post_url=None,
        query_args=None,
        encoding=None,
        **kwargs,
    ):
        """
        :param api: the resource in the server
        :param id: the id of the particular object
        :param method: HTTP method to apply
        :param post_url: optional action to apply
        :param query_args: query arguments for the request
        :param encoding: optional string with the type of encoding, if it is not specified it uses br encoding,
        options are: gzip, compress, deflate, br or identity
        :param kwargs: other arguments to requests.request

        :return: requests.request
        """
        if api[0] == "/" and self.url[-1] == "/":
            api = api[1:]

        url = f"{urljoin(self.url, api)}"

        if url[-1] != "/":
            url = f"{url}/"

        if id is not None:
            url = f"{url}{id}/"

        if post_url is not None:
            if post_url[-1] != "/":
                url = f"{url}{post_url}/"
            else:
                url = f"{url}{post_url}"

        if query_args is not None:
            url = f"{url}?"
            for key, value in query_args.items():
                # A literal + in a UTC offset would decode as a space.
                if isinstance(value, datetime) and value.tzinfo is not None:
                    value = quote(str(value))
                url = f"{url}{key}={value}&"
            url = url[:-1]
        return requests.request(
            method=method,
            url=url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Encoding": encoding,
            },
            **kwargs,
        )

    def get_api(self, api, method="GET", encoding=None, **kwargs):
        return requests.request(
            method=method,
            url=urljoin(self.url, api) + "/",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Encoding": encoding,
            },
            **kwargs,
        )

    @ask_token
    @prepare_encoding
    def get_api_for_id(self, api, id=None, post_url=None, encoding=None, **kwargs):
        """
        api_for_id with a GET request
        """

        return self.api_for_id(
            api=api, id=id, post_url=post_url, encoding=encoding, **kwargs, method="get"
        )

    @ask_token
    @prepare_encoding
    def delete_api_for_id(self, api, id, encoding=None, **kwargs):
        """
        api_for_id with a DELETE request
        """
        return self.api_for_id(
            api=api, id=id, encoding=encoding, **kwargs, method="delete"
        )

    @ask_token
    @prepare_encoding
    def put_api_for_id(self, api, id, payload, encoding=None, **kwargs):
        """
        api_for_id with a PUT request
        """
        return self.api_for_id(
            api=api, id=id, json=payload, method="put", encoding=encoding, **kwargs
        )

    @ask_token
    @prepare_encoding
    def patch_api_for_id(self, api, id, payload, encoding=None, **kwargs):
        """
        api_for_id with a PATCH request
        """
        return self.api_for_id(
            api=api, id=id, json=payload, method="patch", encoding=encoding, **kwargs
        )

    @ask_token
    @prepare_encoding
    def post_api_for_id(self, api, id, encoding=None, **kwargs):
        """
        api_for_id with a POST request
        """
        return self.api_for_id(
            api=api, id=id, method="post", encoding=encoding, **kwargs
        )

    @ask_token
    @prepare_encoding
    def create_api(self, api, encoding=None, **kwargs):
        return requests.post(
            urljoin(self.url, api),
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Encoding": encoding,
            },
            **kwargs,
        )

    @log_call
    @prepare_encoding
    def sign_up(self, username, email, pwd, encoding=None):
        """
        Sign-up to the server. Creates a new user or returns error.

        :param str username: username
        :param str email: email
        :param str pwd: password
        :param str encoding: the type of encoding used in the call. Defaults to 'br'

        :return: a dictionary with a token inside
        """
        return requests.post(
            urljoin(self.url, "signup/"),
            json={"username": username, "password": pwd, "email": email},
            headers={"Content-Encoding": encoding},
        )

    @log_call
    def is_alive(self):
        """
        Asks the server if it's alive
        """
        return requests.get(urljoin(self.url, "health/"))

    @prepare_encoding
    def login(self, username, pwd, totp_code=None, encoding=None):
        """
        Log-in to the server.

        :param str username: username
        :param str pwd: password
        :param str totp_code: the TOTP (or backup) code from the
          authenticator app, needed when the user has two-factor
          authentication enabled
        :param str encoding: the type of encoding used in the call. Defaults to 'br'

        :return: a dictionary with a token inside
        """
        payload = {"username": username, "password": pwd}
        if totp_code is not None:
            payload["totp_code"] = totp_code
        response = requests.post(
            urljoin(self.url, "login/"),
            json=payload,
            headers={"Content-Encoding": encoding},
        )
        # When two-factor authentication is pending the response is a 200
        # without a token (mfa_required / mfa_setup_required flags instead)
        if response.status_code == 200 and "token" in response.json():
            body = response.json()
            self.token = body["token"]
            # Interactive logins also return a refresh token (service users
            # and refresh-disabled deployments return only the access token)
            self.refresh_token = body.get("refresh_token")
        return response

    def refresh(self, encoding=None):
        """
        Renews the short-lived access token using the stored refresh token
        (interactive sessions). On success the access token and the rotated
        refresh token are stored for subsequent calls.

        :param str encoding: the type of encoding used in the call
        :return: the requests response; on success its json has a new 'token'
        """
        if not self.refresh_token:
            raise CornFlowApiError(
                "No refresh token available: log in again (or use an API key)."
            )
        response = requests.post(
            urljoin(self.url, "token/refresh/"),
            json={"refresh_token": self.refresh_token},
            headers={"Content-Encoding": encoding},
        )
        if response.status_code == 200 and "token" in response.json():
            body = response.json()
            self.token = body["token"]
            self.refresh_token = body.get("refresh_token")
        return response

    def logout(self, encoding=None):
        """
        Revokes the current refresh-token session on the server and clears the
        locally stored tokens. Idempotent when there is nothing to revoke.

        :param str encoding: the type of encoding used in the call
        :return: the requests response, or None when there was no session
        """
        response = None
        if self.refresh_token:
            response = requests.post(
                urljoin(self.url, "logout/"),
                json={"refresh_token": self.refresh_token},
                headers={"Content-Encoding": encoding},
            )
        self.token = None
        self.refresh_token = None
        return response

    def set_api_key(self, api_key):
        """
        Uses a personal API key as the credential for subsequent calls,
        instead of a session token obtained through login(). The API key is a
        long-lived bearer token that must have been generated beforehand
        (through the UI, create_api_key() or the `cornflow users api_key` CLI).

        :param str api_key: the personal API key
        """
        self.token = api_key
        # An API-key session is not refreshable
        self.refresh_token = None

    @ask_token
    @prepare_encoding
    def create_api_key(self, totp_code=None, read_only=False, encoding=None):
        """
        Generates a personal API key for the currently logged-in user (a
        prior login() with password and, if required, TOTP is needed). The
        key is a long-lived bearer credential returned only once. Generating
        a new key revokes the previous one.

        :param str totp_code: a fresh TOTP code, required when the user has
          two-factor authentication enabled and the server enforces the
          step-up (API_KEY_STEPUP_TOTP)
        :param bool read_only: request a read-only key, refused by the server
          on any request that is not a GET (for reporting / BI consumers)
        :param str encoding: the type of encoding used in the call. Defaults to 'br'

        :return: the requests response; on success its json has 'api_key'
        """
        payload = {}
        if totp_code is not None:
            payload["totp_code"] = totp_code
        if read_only:
            payload["scope"] = "read"
        return requests.post(
            urljoin(self.url, "user/api-key/"),
            json=payload,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Encoding": encoding,
            },
        )

    @ask_token
    @log_call
    @prepare_encoding
    def create_instance(
        self, data, name=None, description="", schema="solve_model_dag", encoding=None
    ):
        """
        Uploads an instance to the server

        :param dict data: data according to json-schema for the problem
        :param str name: name for instance
        :param str description: description of the instance
        :param str schema: name of problem to solve
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        if name is None:
            try:
                name = data["parameters"]["name"]
            except IndexError:
                raise CornFlowApiError("The `name` argument needs to be filled")
        payload = dict(data=data, name=name, description=description, schema=schema)
        return self.create_api("instance/", json=payload, encoding=encoding)

    @ask_token
    @log_call
    @prepare_encoding
    def create_case(
        self,
        name,
        schema,
        data=None,
        parent_id=None,
        description="",
        solution=None,
        encoding=None,
    ):
        """
        Uploads a case to the server

        :param dict data: data according to json-schema for the problem
        :param str name: name for case
        :param str description: description of case
        :param str schema: name of problem of case
        :param str parent_id: id of the parent directory in the tree structure
        :param dict solution: optional solution data to store inside case
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        payload = dict(
            name=name,
            description=description,
            schema=schema,
            parent_id=parent_id,
        )
        # Both data AND solution are optional.
        # data is optional in directories.
        # solutions in unsolved instances
        if data is not None:
            payload["data"] = data
        if solution is not None:
            payload["solution"] = solution
        return self.create_api("case/", json=payload, encoding=encoding)

    @ask_token
    @log_call
    @prepare_encoding
    def create_instance_file(
        self, filename, name, description="", minimize=True, encoding=None
    ):
        """
        Uploads a file to the server to be parsed into an instance

        :param str filename: path to filename to upload
        :param str name: name for instance
        :param str description: description of the instance
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        with open(filename, "rb") as file:
            return self.create_api(
                "instancefile/",
                data=dict(name=name, description=description, minimize=minimize),
                files=dict(file=file),
                encoding=encoding,
            )

    @log_call
    @ask_token
    @prepare_encoding
    def create_execution(
        self,
        instance_id,
        config,
        name="test1",
        description="",
        schema="solve_model_dag",
        encoding=None,
        run=True,
    ):
        """
        Creates an execution from a (previously) uploaded instance

        :param str instance_id: id for the instance
        :param str name: name for the execution
        :param str description: description of the execution
        :param dict config: execution configuration
        :param str schema: name of the problem to solve
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        :param bool run: if the execution should be run or not
        """
        api = "execution/"
        payload = dict(
            config=config,
            instance_id=instance_id,
            name=name,
            description=description,
            schema=schema,
        )
        if not run:
            api += "?run=0"
        return self.create_api(api, json=payload, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def relaunch_execution(
        self,
        execution_id,
        config,
        encoding=None,
        run=True,
    ):
        """
        Relaunches an existing execution

        :param str execution_id: id for the execution
        :param dict config: execution configuration
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        :param bool run: if the execution should be run or not
        """
        api = "execution/" + execution_id + "/relaunch/"
        payload = dict(
            config=config,
        )
        if not run:
            api += "?run=0"
        return self.create_api(api, json=payload, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def create_execution_data_check_kpis(
        self,
        execution_id,
        encoding=None,
        run=True,
    ):
        """
        Creates an execution to check the instance and solution of an execution

        :param str execution_id: id for the execution to check
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        :param bool run: if the execution should be run or not
        """
        api = "data-check-kpis/execution/"
        post_url = ""
        if not run:
            post_url = "?run=0"
        url = urljoin(urljoin(self.url, api) + "/", str(execution_id) + "/" + post_url)
        return requests.request(
            method="post",
            url=url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Encoding": encoding,
            },
        )

    @log_call
    @ask_token
    @prepare_encoding
    def create_instance_data_check(
        self,
        instance_id,
        encoding=None,
        run=True,
    ):
        """
        Creates an execution to check an instance

        :param str instance_id: id for the instance to check
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        :param bool run: if the execution should be run or not
        """
        api = "data-check-kpis/instance/"
        post_url = ""
        if not run:
            post_url = "?run=0"
        url = urljoin(urljoin(self.url, api) + "/", str(instance_id) + "/" + post_url)
        return requests.request(
            method="post",
            url=url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Encoding": encoding,
            },
        )

    @log_call
    @ask_token
    @prepare_encoding
    def create_case_data_check_kpis(
        self,
        case_id,
        encoding=None,
        run=True,
    ):
        """
        Creates an execution to check the instance and solution of a case

        :param str case_id: id for the case to check
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        :param bool run: if the execution should be run or not
        """
        api = "data-check-kpis/case/"
        post_url = ""
        if not run:
            post_url = "?run=0"
        url = urljoin(urljoin(self.url, api) + "/", str(case_id) + "/" + post_url)
        return requests.request(
            method="post",
            url=url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Encoding": encoding,
            },
        )

    @ask_token
    @prepare_encoding
    def get_data(self, execution_id, encoding=None):
        """
        Downloads the data from an execution

        :param str execution_id: id for the execution
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api_for_id(api="dag/", id=execution_id, encoding=encoding)

    @ask_token
    @prepare_encoding
    def write_solution(self, execution_id, encoding=None, **kwargs):
        """
        Edits an execution

        :param str execution_id: id for the execution
        :param kwargs: optional data to edit
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.put_api_for_id(
            "dag/", id=execution_id, encoding=encoding, payload=kwargs
        )

    @ask_token
    @prepare_encoding
    def write_instance_checks(self, instance_id, encoding=None, **kwargs):
        """"""
        return self.put_api_for_id(
            "dag/instance/", id=instance_id, encoding=encoding, payload=kwargs
        )

    @ask_token
    @prepare_encoding
    def write_case_checks_kpis(self, case_id, encoding=None, **kwargs):
        """"""
        return self.put_api_for_id(
            "dag/case/", id=case_id, encoding=encoding, payload=kwargs
        )

    @ask_token
    def write_execution_files(
        self, execution_id, execution_files_status, execution_file=None
    ):
        if not execution_file:
            return self.post_api_for_id(
                "execution/files/",
                id=execution_id,
                data={"execution_files_status": execution_files_status},
            )
        return self.post_api_for_id(
            "execution/files/",
            id=execution_id,
            data={"execution_files_status": execution_files_status},
            files={
                "execution_file": ("execution.zip", execution_file, "application/zip")
            },
        )

    @log_call
    @ask_token
    @prepare_encoding
    def stop_execution(self, execution_id, encoding=None):
        """
        Interrupts an ongoing execution

        :param str execution_id: id for the execution
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.post_api_for_id(
            api="execution/", id=execution_id, encoding=encoding
        )

    @ask_token
    @prepare_encoding
    def manual_execution(self, instance_id, config, name, encoding=None, **kwargs):
        """
        Uploads an execution from solution data

        :param str instance_id: id for the instance
        :param str name: name for execution
        :param str description: description of the execution
        :param dict config: execution configuration
        :param str schema: name of the problem to solve
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        :param kwargs: contents of the solution (inside data)
        """
        payload = dict(config=config, instance_id=instance_id, name=name, **kwargs)
        return self.create_api("dag/", json=payload, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def get_results(self, execution_id, encoding=None):
        """
        Downloads results from an execution

        :param str execution_id: id for the execution
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api_for_id(api="execution/", id=execution_id, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def get_status(self, execution_id, encoding=None):
        """
        Downloads the current status of an execution

        :param str execution_id: id for the execution
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api_for_id(
            api="execution/", id=execution_id, post_url="status", encoding=encoding
        )

    @log_call
    @ask_token
    @prepare_encoding
    def update_status(self, execution_id, payload, encoding=None):
        """
        Updates the status of the execution from queued to running when solved.

        :param str execution_id: id for the execution
        :param dict payload: code of the updated status for the execution
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.put_api_for_id(
            api="execution/",
            id=execution_id,
            payload=payload,
            encoding=encoding,
            post_url="status",
        )

    @log_call
    @ask_token
    @prepare_encoding
    def get_log(self, execution_id, encoding=None):
        """
        Downloads the log for an execution

        :param str execution_id: id for the execution
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api_for_id(
            api="execution/", id=execution_id, post_url="log", encoding=encoding
        )

    @log_call
    @ask_token
    @prepare_encoding
    def get_solution(self, execution_id, encoding=None):
        """
        Downloads the solution data for an execution

        :param str execution_id: id for the execution
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api_for_id(
            api="execution/", id=execution_id, post_url="data", encoding=encoding
        )

    @log_call
    @ask_token
    @prepare_encoding
    def get_all_instances(self, params=None, encoding=None):
        """
        Downloads all the user's instances

        :param dict params: optional filters
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api("instance", params=params, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def get_all_cases(self, params=None, encoding=None):
        """
        Downloads all the user's cases

        :param dict params: optional filters
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api("case", params=params, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def get_all_executions(self, params=None, encoding=None):
        """
        Downloads all the user's executions

        :param dict params: optional filters
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api("execution", params=params, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def get_all_users(self, encoding=None):
        """
        Downloads all the users in the server
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api("user", encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def get_one_user(self, user_id, encoding=None):
        """
        Downloads all information on a user

        :param str user_id: user id
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api_for_id(api="user", id=user_id, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def get_one_instance(self, reference_id, encoding=None):
        """
        Downloads header of an instance

        :param str reference_id: id for the instance
        :param str encoding: the type of encoding used in the call. Defaults to 'br'

        """
        return self.get_api_for_id(api="instance", id=reference_id, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def get_one_instance_data(self, reference_id, encoding=None):
        """
        Downloads instance data

        :param str reference_id: id for the instance
        :param str encoding: the type of encoding used in the call. Defaults to 'br'

        """
        return self.get_api_for_id(
            api="instance", id=reference_id, post_url="data", encoding=encoding
        )

    @log_call
    @ask_token
    @prepare_encoding
    def get_one_case(self, reference_id, encoding=None):
        """
        Downloads header of a case

        :param str reference_id: id for the case
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api_for_id(api="case", id=reference_id, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def get_one_case_data(self, reference_id, encoding=None):
        """
        Downloads case data

        :param str reference_id: id for the case
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api_for_id(
            api="case", id=reference_id, post_url="data", encoding=encoding
        )

    @log_call
    @ask_token
    @prepare_encoding
    def put_one_case(self, reference_id, payload, encoding=None):
        """
        Edits a case

        :param int reference_id: id for the case
        :param dict payload: data to edit
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.put_api_for_id(
            api="case", id=reference_id, payload=payload, encoding=encoding
        )

    @log_call
    @ask_token
    @prepare_encoding
    def put_one_instance(self, reference_id, payload, encoding=None):
        """
        Edits an instance

        :param str reference_id: id for the instance
        :param dict payload: data to edit
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.put_api_for_id(
            api="instance", id=reference_id, payload=payload, encoding=encoding
        )

    @log_call
    @ask_token
    @prepare_encoding
    def put_one_execution(self, reference_id, payload, encoding=None):
        """
        Edits an execution

        :param str reference_id: id for the execution
        :param dict payload: data to edit
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.put_api_for_id(
            api="execution", id=reference_id, payload=payload, encoding=encoding
        )

    @log_call
    @ask_token
    @prepare_encoding
    def patch_one_case(self, reference_id, payload, encoding=None):
        """
        Patch a case

        :param str reference_id: id for the case
        :param dict payload: data to edit
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.patch_api_for_id(
            api="case", id=reference_id, payload=payload, encoding=encoding
        )

    @log_call
    @ask_token
    @prepare_encoding
    def delete_one_instance(self, reference_id, encoding=None):
        """
        Delete an instance

        :param str reference_id: id for the instance
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.delete_api_for_id(
            api="instance", id=reference_id, encoding=encoding
        )

    @log_call
    @ask_token
    @prepare_encoding
    def delete_one_case(self, reference_id, encoding=None):
        """
        Deletes a case

        :param int reference_id: id for the case
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.delete_api_for_id(api="case", id=reference_id, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def delete_one_execution(self, reference_id, encoding=None):
        """
        Deletes an execution

        :param int reference_id: id for the execution
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.delete_api_for_id(
            api="execution", id=reference_id, encoding=encoding
        )

    @ask_token
    @prepare_encoding
    def get_schema(self, dag_name, encoding=None):
        """
        Downloads schemas for a problem

        :param str dag_name: id for the problem
        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api_for_id(api="schema", id=dag_name, encoding=encoding)

    @ask_token
    @prepare_encoding
    def get_all_schemas(self, encoding=None):
        """
        Downloads all problems' (aka as app's) names

        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api("schema", encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def get_deployed_dags(self, encoding=None):
        """
        Downloads the deployed dags in cornflow in order to update them

        :param str encoding: the type of encoding used in the call. Defaults to 'br'
        """
        return self.get_api("dag/deployed", encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def create_deployed_dag(
        self,
        name: str,
        instance_schema: dict,
        instance_checks_schema: dict,
        solution_schema: dict,
        solution_checks_schema: dict,
        config_schema: dict,
        kpis_schema: dict = None,
        description: str = None,
        encoding=None,
    ):
        if name is None:
            return {"error": "No dag name was given"}
        payload = dict(
            id=name,
            description=description,
            instance_schema=instance_schema,
            solution_schema=solution_schema,
            instance_checks_schema=instance_checks_schema,
            solution_checks_schema=solution_checks_schema,
            kpis_schema=kpis_schema,
            config_schema=config_schema,
        )
        return self.create_api("dag/deployed/", json=payload, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def put_deployed_dag(self, dag_id, data, encoding=None):
        return self.put_api_for_id(
            "dag/deployed/", dag_id, payload=data, encoding=encoding
        )

    @log_call
    @ask_token
    @prepare_encoding
    def get_example_list(self, dag_name, encoding=None):
        return self.get_api_for_id(api="example", id=dag_name, encoding=encoding)

    @log_call
    @ask_token
    @prepare_encoding
    def get_one_example(self, dag_name, example_name, encoding=None):
        return self.get_api_for_id(
            api="example", id=f"{dag_name}/{example_name}", encoding=encoding
        )


class CornFlowApiError(Exception):
    """
    CornFlow returns an error
    """

    pass


def arg_to_value(
    some_string, replace_underscores_with_spaces=False, force_number=False
):
    if replace_underscores_with_spaces:
        some_string = re.sub(pattern=r"_", repl=r" ", string=some_string)
    if some_string[0] == "'" and some_string[-1] == "'":
        # this means its a string, no need to continue
        return some_string[1:-1]
    if not force_number:
        return some_string
    if some_string.isdigit():
        return int(some_string)
    # TODO: probably other edge cases, such as boolean.
    try:
        return float(some_string)
    except ValueError:
        return some_string


def get_tuple_from_root(rest: str, **kwargs):
    if not rest:
        # it matches exactly, no index.
        raise CornFlowApiError("There is not rest: there is just one variable")

    if rest[0] == "(":
        # key is a tuple.
        args = re.split(",_?", rest[1:-1])
        kwargs = {**kwargs, "force_number": True}
        new_args = [arg_to_value(arg, **kwargs) for arg in args if arg != ""]
        return tuple(new_args)
    # key is a single value
    return arg_to_value(rest, **kwargs)


def group_variables_by_name(_vars, names_list, **kwargs):
    # this is an experimental function that assumes the following:
    # 1. keys do not have special characters: -+[] ->/
    # 2. key can be a tuple or a single string.
    # 3. if a tuple, they can be an integer or a string.
    #
    # it dos not permit the nested dictionary format of variables
    # we copy it because we will be taking out already seen variables
    _vars = dict(_vars)
    __vars = {k: {} for k in names_list}
    for root in names_list:
        # 1. match root name to variables
        candidates = {name: obj for name, obj in _vars.items() if name.startswith(root)}
        # 2 extract and store said variables
        try:
            __vars[root] = {
                get_tuple_from_root(name[len(root) + 1 :], **kwargs): obj
                for name, obj in candidates.items()
            }
        except CornFlowApiError:
            __vars[root] = list(candidates.values())[0]
        # 3. take out from list
        for name in candidates:
            _vars.pop(name)
    return __vars
