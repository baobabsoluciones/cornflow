version 1.4.0
--------------
- released: pending
- description: Two-factor login, renewable sessions and personal API keys
- changelog:
    - Two-factor authentication
        ``login`` accepts a ``totp_code`` argument (the code from the authenticator app or a backup
        code) for users with two-factor authentication enabled. ``CornFlow.login`` raises
        ``CornFlowApiError`` when the server answers without a token because the second factor is
        still pending.

        Breaking change: ``totp_code`` is the third argument of ``login`` in ``CornFlow`` and
        ``RawCornFlow``, before ``encoding``: calls that pass ``encoding`` by position must pass it by
        name (``encoding=...``).

    - Session renewal
        When the server issues refresh tokens, ``login`` stores the refresh token next to the access
        token. If a call is rejected because the access token has expired (401, or the 400 with the
        expiry message that older servers return), the client renews the session once through
        ``token/refresh/`` and repeats the call. ``refresh`` renews the session explicitly.

    - Closed session error
        If the renewal is rejected with 401 because the session has been closed (inactivity or
        maximum session length), the call raises ``CornFlowApiError`` with a message that asks to log
        in again and recommends a personal API key for unattended processes.

    - Logout
        ``logout`` revokes the session on the server and clears the tokens stored in the client.

    - Personal API keys
        ``set_api_key`` uses a personal API key instead of a session token: a long-lived credential
        with no session to renew, meant for unattended processes. ``create_api_key`` generates one for
        the logged-in user (``totp_code`` when the server asks for it, ``read_only`` for a key that
        only allows GET requests). Generating a new key replaces the previous one, which keeps working
        during the rotation grace period of the server.

    - Airflow
        ``connect_to_cornflow`` uses the personal API key in ``CORNFLOW_SERVICE_API_KEY`` when it is
        defined, instead of logging in with the credentials of the ``CF_URI`` connection. When a task
        fails, the Airflow utilities send the error state together with the Airflow log, so that the
        execution keeps its error state (cornflow 1.4.0 no longer changes the state when only the log
        is saved). The saved log of a failed task also carries the traceback of the error, which
        Airflow only writes to the log file after the task has finished, and the traceback is saved
        even when the log file is not found. The log file is located with the
        ``[logging] log_filename_template`` setting of Airflow, with the default layouts as a fallback,
        and only its last 100,000 characters are saved.

version 1.3.9
--------------
- released: 2026-10-19
- description: Airflow 3 support, automatic DAG permissions and security update
- changelog:
    - Airflow 3.2.2
        The Airflow image is upgraded from 2.9.1 to 3.2.2. The webserver is replaced by the
        api-server and a standalone dag-processor is now required. The Airflow client in
        cornflow-client detects the API version (v1 or v2) and authenticates with basic auth or
        JWT accordingly, so it keeps working against Airflow 2 deployments. Internal DAGs are
        adapted to Airflow 3 (no ORM access from tasks, ``schedule`` instead of
        ``schedule_interval``). A new ``airflow-k8s`` image and a Helm chart are provided.

    - DAG permissions
        Permissions are now created when a deployed DAG is registered or updated, without
        having to run the ``register_dag_permissions`` command. With ``OPEN_DEPLOYMENT=0``,
        admin users are granted access to every DAG along with service users. Fixed a case
        where a single new permission was not saved.

    - Security update
        Upgrade PyJWT to 2.15.1, cryptography to 50.0.2, requests to 2.33.0 and setuptools
        to 83.0.0.

version 1.3.8
--------------
- released: 2026-09-25
- description: Bug fixes
- changelog:
    - Bulk update and soft deleted rows
        Resending a row that had been soft deleted through a bulk update now reactivates it: its
        `deleted_at` is cleared and the update is applied, so the record becomes visible again on the
        reads. Previously the row was updated in place but stayed deleted, while the call answered
        201. If no row matches on the unique fields but the payload carries the `id` of a soft deleted
        row, that row is reactivated instead of failing on the primary key. Models without soft delete
        keep the previous behaviour.

    - Databricks backend configuration
        When the Databricks backend is selected, the required environment variables
        (DATABRICKS_HOST, DATABRICKS_CLIENT_SECRET, DATABRICKS_TOKEN_ENDPOINT, DATABRICKS_EP_CLUSTERS,
        DATABRICKS_CLIENT_ID) are validated on startup, and a clear fatal error lists the missing ones.
        DATABRICKS_HEALTH_PATH defaults to "default path" when not set.

    - Emails
        Fixed the email body being attached twice, which made some clients render it twice or flag
        the message as malformed.

version 1.3.7
--------------
- released: 2026-07-10
- description: Performance improvement
- changelog:
    - Improve performance of executions endpoint
    - Add bug fix for when using click 8.4.0 with celery executor.

version 1.3.6
--------------
- released: 2026-06-25
- description: Security update and performance improvement
- changelog:
    - Upgrade cryptography to 48.0.1 and PyJWT to 2.13.0
    - Improve performance of executions endpoint

version 1.3.5
--------------
- released: 2026-06-03
- description: KPIs in data checks, execution output files and new role
- changelog:
    - KPIs in data checks
        Executions and cases can now generate/re-generate and validate KPIs as part of the data-check flow. Solvers
        can define a KPI schema for their solutions, and the result is validated against it. The rostering
        example includes an implementation. New KPI-aware data-check endpoints are added alongside the
        existing data-check endpoints, which remain available.

    - Execution output files
        Adds the ability to generate output files for executions. These files are produced as part of the
        workflow run in Airflow, which follows the sequence:

        instance checks → solve → solution checks → KPIs → output files

        Each step gates the next:
        - **Instance checks** run first. If they report critical errors, the solver is not run and **no
          output files are generated**.
        - The **solver** runs. If no solution is found, output files are still produced based on the
          available data (instance checks).
        - **Solution checks** run on the solution. **KPIs are only generated when the solution checks
          report no errors**; if the solution has errors, KPIs are skipped.
        - **Output files** are then generated from the instance checks, solution, solution checks, and
          KPIs. Whether files are produced depends on the solver's `generate_output_files`
          implementation — if it returns nothing, files are reported as not generated.

        Each execution tracks the status of its files (not generated, ready/OK, out of date, deleted, or
        error), each with an associated message. If file generation fails at any point, the status is set
        to error. New endpoints let clients fetch these files and trigger regeneration, and a scheduled
        cleanup job removes stale execution files from the backend. Database migrations are included for
        the new fields.

    - Roles
        Adds a new "dummy" role with a limited set of permissions (read/update user detail, read user
        roles).

    -  Other changes
        Expanded test coverage for the new features.

version 1.3.4
--------------

- released: 2026-04-20
- description: Each user can get their role
- changelog:
    - Each user can get their role


version 1.3.3
--------------

- released: 2026-03-18
- description: Security release
- changelog:
    - updated some requirements

version 1.3.1
--------------

- released: 2026-03-05
- description: Security release
- changelog:
    - fixed versions in requirements, no more ranges
    - updated some requirements


version 1.3.0
--------------

- released: 2026-02-12
- description: new version of cornflow with new features and bug fixes.
- changelog:
    - added new method names that are clearer and more generic.
    - added new exception classes for better error handling.

Cornflow Client Updates (Python Library)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

1. New Method Names Available
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

If you use the Cornflow Python client (``cornflow-client``), we've added new method names that are clearer and more generic:

+---------------------------+------------------------------+----------------------------------+
| What You Used Before      | What You Can Use Now         | Status                           |
+===========================+==============================+==================================+
| ``get_dag_info()``        | ``get_workflow_info()``      | ✅ Both work (old shows warning) |
+---------------------------+------------------------------+----------------------------------+
| ``run_dag()``             | ``run_workflow()``           | ✅ Both work (old shows warning) |
+---------------------------+------------------------------+----------------------------------+
| ``get_dag_run_status()``  | ``get_run_status()``         | ✅ Both work (old shows warning) |
+---------------------------+------------------------------+----------------------------------+

**Example of the change:**

.. code-block:: python

   # Old way (still works but shows warning)
   client.run_dag(execution_id="123", dag_name="solve_model_dag")

   # New way (recommended)
   client.run_workflow(execution_id="123", workflow_name="solve_model_dag")

**What you need to do:**

- **Optional:** Update to the new method names when convenient
- **Required eventually:** The old names will be removed in a future major version (2.0.0)
- For now, both work - you'll just see deprecation warnings with the old names

2. Changed Exception Classes
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

**Exception Classes:**

+--------------------------------------------------------+--------------------------------------------------------+-------------------+
| Old Import                                             | New Import                                             | Status            |
+========================================================+========================================================+===================+
| ``from cornflow_client.constants import AirflowError`` | Still works (no change needed)                         | ✅ Still available |
+--------------------------------------------------------+--------------------------------------------------------+-------------------+
| N/A                                                    | ``from cornflow_client.constants import DatabricksError`` | ✨ New class      |
+--------------------------------------------------------+--------------------------------------------------------+-------------------+
| N/A                                                    | ``from cornflow_client.constants import OrchError``    | ✨ New base class |
+--------------------------------------------------------+--------------------------------------------------------+-------------------+

**Example:**

.. code-block:: python

   # If you were catching AirflowError
   from cornflow_client.constants import AirflowError

   try:
       client.run_workflow(...)
   except AirflowError as e:
       print(f"Execution failed: {e}")

   # New: You can also catch the base class for both backends
   from cornflow_client.constants import OrchError

   try:
       client.run_workflow(...)
   except OrchError as e:  # Catches both AirflowError and DatabricksError
       print(f"Execution failed: {e}")

**What you need to do:**

- **Optional:** Consider catching ``OrchError`` instead of ``AirflowError`` if you want to handle both backends
- ``AirflowError`` still works and is not deprecated
- ``DatabricksError`` is available if you need backend-specific error handling

version 1.2.6
--------------

- released: 2025-10-31
- description: New check control
- changelog:
    - When a check has a coding error, it is now displayed in the instance/solution checks with the message: "The execution of the check has failed. Please contact support."

version 1.2.5
--------------

- released: 2025-10-09
- description: bump version code to stay up to date with cornflow-server.
- changelog:
    - updated cornflow-client to version 1.2.5


version 1.2.4
--------------

- released: 2025-07-08
- description: new version of cornflow with new features and bug fixes.
- changelog:
    - fixed error on parameter parsing for gurobi.
    - changed requests version to 2.32.4 due to security issues.

version 1.2.3
--------------

- released: 2025-06-10
- description: Bug fixes for permissions management and view handling
- changelog:
    - Fixed view modification functionality that was not properly updating URL rules and endpoint configurations.
    - Resolved permission deletion issues where orphaned permissions were not being correctly removed from the database.
    - Enhanced custom roles functionality to work properly with external applications. For detailed configuration information, please refer to the Cornflow documentation.


version 1.2.2
--------------

- released: 2025-05-21
- description: Small changes on execution endpoint and sonarqube related changes
- changelog:
    - Added fields of username and updated at to GET /execution/ response
    - Added flexibility to /execution/ get-detail schema (for config read)
    - Added new action (sonarqube related)


version 1.2.1
--------------

- released: 2025-04-03
- description: security update
- changelog:
    - updated gunicorn version to 23.0.0
    - updated cryptography version to 44.0.1


version 1.2.0
--------------

- released: 2025-03-12
- description: new features
- changelog:
    - fixed `get_solver_config` method.
    - added method to run automatically `Instance` and `Experiment` checks.
    - changed the way the token is sent on cornflow-client library.

version 1.1.5
--------------

- released: 2025-01-14 
- description: added support for python 3.12
- changelog:
    - added support for python 3.12.
    - dropped support for python 3.8.
    - updated requirements versions.

version 1.1.4
------------

- released: 2024-12-05
- description: same version as previous one.
- changelog:
    - new version due to pypi outage and problems with the version uploaded

version 1.1.3
------------

- released: 2024-12-05
- description: changes to json schemas validation on airflow.
- changelog:
    - changed the json schema validation on airflow so that solution, instance checks and solution checks are correctly reviewed.
    - added some small changes to make sure that future compatibility with new version of libraries is ready.
    - added a reconnect from airflow to cornflow to make sure that if the model fails we can get back as much as possible.


version 1.1.1
--------------

- released: 2024-09-18
- description: small security fixes
- changelog:
    - bump PuLP to version 2.9.0
    - bump requests to version 2.32.3
    - modified branch structure on repository.
    - minor changes to documentation

version 1.1.0
--------------

- released: 2024-05-22
- description: Changed the way test cases are stored
- changelog:
  - changed the way test cases are stored.
  - changed what the log stores when solverolving the application.


version 1.0.16
---------------

- released: 2023-10-20
- description: Small fixes to the cornflow-client
- changelog:

version 1.0.15
---------------

- released: 2023-10-04
- description: dropped Python 3.7 support
- changelog:
    - dropped python 3.7 support as will the rest of components.


version 1.0.14
---------------

- released: 2023-10-03
- description: added pandas dependency due to ortools missing pandas as their own dependency
- changelog:
    - added pandas (>=1.5.2) dependency due to ortools missing pandas as their own dependency

version 1.0.13
---------------

- released: 2023-05-04
- description: bugfix on error handling in dag solving workflow
- changelog:
    - bugfix on error handling in dag solving workflow
    - calls to cornflow now use the raw client.

version 1.0.12
---------------

- released: 2023-04-21
- description: added solver paramaeter translation function
- changelog:
    - added solver paramaeter translation function

version 1.0.11
----------------

- released: 2023-03-17
- description: change the way airflow api behaves doing the is_alive check.
- changelog:
    - change the way airflow api behaves doing the is_alive check.
