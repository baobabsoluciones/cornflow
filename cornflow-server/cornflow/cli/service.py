import os
import subprocess
import sys
import time
import logging
from logging import error

# Configure a logger for the service module
logger = logging.getLogger("cornflow.service")
logger.setLevel(logging.INFO)

# Add console handler if not already present
if not logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    formatter = logging.Formatter("%(asctime)s [%(name)s] [%(levelname)s] %(message)s")
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    logger.propagate = False

import click
from .utils import get_db_conn
import cornflow
from cornflow.app import create_app
from cornflow.commands import (
    access_init_command,
    create_user_with_role,
    register_deployed_dags_command,
    register_dag_permissions_command,
    update_schemas_command,
    update_dag_registry_command,
)
from cornflow.shared.const import (
    AUTH_DB,
    AUTH_LDAP,
    AUTH_OID,
    ADMIN_ROLE,
    PLATFORM_ADMIN_ROLE,
    SERVICE_ROLE,
    PLANNER_ROLE,
    DATABRICKS_BACKEND,
    PULSE_BACKEND,
    AIRFLOW_BACKEND,
    OID_PROVIDER_AZURE,
    OID_OTHER,
    USER_ACCESS_ALL_OBJECTS_NO,
)
from cornflow.shared import db
from cornflow.shared.exceptions import ConfigurationError
from cornflow.shared.secret_keys import (
    EPHEMERAL_KEY_SHARED_INFO,
    EPHEMERAL_SECRET_KEY_ENV_VAR,
    uses_random_secret_key,
)
from flask_migrate import Migrate, upgrade

MAIN_WD = "/usr/src/app"


def _share_ephemeral_secret_key(app):
    """
    Security level 1 without FERNET_KEY / SECRET_KEY: passes the random key of
    this startup (generated once, when config.py was imported) to the gunicorn
    workers, so that all of them, and the ones gunicorn recycles, sign with the
    same key. Never writes FERNET_KEY nor SECRET_KEY, and never logs the key.
    """
    if not uses_random_secret_key(app.config):
        return
    os.environ[EPHEMERAL_SECRET_KEY_ENV_VAR] = app.config["SECRET_TOKEN_KEY"]
    logger.info(EPHEMERAL_KEY_SHARED_INFO)


def _create_app_or_exit(factory, environment, cornflow_db_conn):
    """
    Creates the application and stops `service init` with exit code 1 when the
    configuration is not valid: no users are created and gunicorn is not started.
    """
    try:
        return factory(environment, cornflow_db_conn)
    except ConfigurationError as exc:
        logger.error(f"Cornflow can not start: {exc.error}")
        sys.exit(f"FATAL: {exc.error}")


@click.group(name="service", help="Commands to run the cornflow service")
def service():
    """
    This method is empty but it serves as the building block
    for the rest of the commands
    """
    pass


@service.command(name="init", help="Initialize the service")
def init_cornflow_service():
    click.echo("Starting the service")
    os.chdir(MAIN_WD)

    config = _setup_environment_variables()
    _configure_logging(config["cornflow_logging"])

    external_application = config["external_application"]
    environment = config["environment"]
    cornflow_db_conn = config["cornflow_db_conn"]
    external_app_module = config["external_app_module"]

    app = None  # Initialize app to None

    if external_application == 0:
        click.echo("Initializing standard Cornflow application")
        app = _create_app_or_exit(create_app, environment, cornflow_db_conn)
        _share_ephemeral_secret_key(app)
        with app.app_context():
            _initialize_database(app)
            _create_initial_users(
                config["auth"],
                config["cornflow_admin_user"],
                config["cornflow_admin_email"],
                config["cornflow_admin_pwd"],
                config["cornflow_service_user"],
                config["cornflow_service_email"],
                config["cornflow_service_pwd"],
            )
            if config["cornflow_backend"] == AIRFLOW_BACKEND:
                _sync_with_airflow(
                    config["airflow_url"],
                    config["airflow_user"],
                    config["airflow_pwd"],
                    config["open_deployment"],
                    external_app=False,
                )
        _start_application(external_application, environment)

    elif external_application == 1:
        click.echo(f"Initializing Cornflow with external app: {external_app_module}")
        if not external_app_module:
            sys.exit("FATAL: EXTERNAL_APP is 1 but EXTERNAL_APP_MODULE is not set.")

        _setup_external_app()
        from importlib import import_module

        external_app_lib = import_module(external_app_module)
        app = _create_app_or_exit(
            external_app_lib.create_wsgi_app, environment, cornflow_db_conn
        )
        _share_ephemeral_secret_key(app)
        with app.app_context():

            _initialize_database(app, external_app_module)

            _create_initial_users(
                config["auth"],
                config["cornflow_admin_user"],
                config["cornflow_admin_email"],
                config["cornflow_admin_pwd"],
                config["cornflow_service_user"],
                config["cornflow_service_email"],
                config["cornflow_service_pwd"],
            )
            if config["cornflow_backend"] == AIRFLOW_BACKEND:
                _sync_with_airflow(
                    config["airflow_url"],
                    config["airflow_user"],
                    config["airflow_pwd"],
                    config["open_deployment"],
                    external_app=True,
                )
        _start_application(external_application, environment, external_app_module)

    else:
        # This case should ideally be caught earlier or handled differently
        sys.exit(f"FATAL: Invalid EXTERNAL_APP value: {external_application}")


def _setup_environment_variables():
    """Reads environment variables, sets defaults, and returns config values."""

    environment = os.getenv("FLASK_ENV", "development")
    os.environ["FLASK_ENV"] = environment

    ###################################
    # Global defaults and back-compat #
    ###################################
    # cornflow backend selection
    cornflow_backend = os.getenv("CORNFLOW_BACKEND", str(AIRFLOW_BACKEND))
    os.environ["CORNFLOW_BACKEND"] = cornflow_backend
    cornflow_backend = int(cornflow_backend)
    # Airflow global default conn
    if cornflow_backend == AIRFLOW_BACKEND:
        airflow_user = os.getenv("AIRFLOW_USER", "admin")
        airflow_pwd = os.getenv("AIRFLOW_PWD", "admin")
        airflow_url = os.getenv("AIRFLOW_URL", "http://webserver:8080")
        os.environ["AIRFLOW_USER"] = airflow_user
        os.environ["AIRFLOW_PWD"] = airflow_pwd
        os.environ["AIRFLOW_URL"] = airflow_url
    elif cornflow_backend == DATABRICKS_BACKEND:
        required_databricks_vars = [
            "DATABRICKS_HOST",
            "DATABRICKS_CLIENT_SECRET",
            "DATABRICKS_TOKEN_ENDPOINT",
            "DATABRICKS_EP_CLUSTERS",
            "DATABRICKS_CLIENT_ID",
        ]
        missing = [var for var in required_databricks_vars if not os.getenv(var)]
        if missing:
            sys.exit(
                "FATAL: the Databricks backend requires the following environment "
                f"variables to be set: {', '.join(missing)}"
            )
        databricks_url = os.getenv("DATABRICKS_HOST")
        databricks_auth_secret = os.getenv("DATABRICKS_CLIENT_SECRET")
        databricks_token_endpoint = os.getenv("DATABRICKS_TOKEN_ENDPOINT")
        databricks_ep_clusters = os.getenv("DATABRICKS_EP_CLUSTERS")
        databricks_client_id = os.getenv("DATABRICKS_CLIENT_ID")
        databricks_health_path = os.getenv("DATABRICKS_HEALTH_PATH", "default path")
        os.environ["DATABRICKS_HEALTH_PATH"] = databricks_health_path
        os.environ["DATABRICKS_HOST"] = databricks_url
        os.environ["DATABRICKS_CLIENT_SECRET"] = databricks_auth_secret
        os.environ["DATABRICKS_TOKEN_ENDPOINT"] = databricks_token_endpoint
        os.environ["DATABRICKS_EP_CLUSTERS"] = databricks_ep_clusters
        os.environ["DATABRICKS_CLIENT_ID"] = databricks_client_id
    elif cornflow_backend == PULSE_BACKEND:
        # Models are registered in cornflow by Pulse (register Job), so there is
        # nothing to synchronize at startup.
        pulse_url = os.getenv("PULSE_URL")
        if not pulse_url:
            sys.exit(
                "FATAL: the Pulse backend requires the environment variable PULSE_URL"
            )
        # The Pulse API always requires its shared token (PULSE_API_TOKEN in Pulse)
        if not os.getenv("PULSE_TOKEN"):
            sys.exit(
                "FATAL: the Pulse backend requires the environment variable PULSE_TOKEN"
            )
    else:
        raise Exception("Selected backend not among valid options")
    # Cornflow app config
    os.environ.setdefault("cornflow_url", "http://cornflow:5000")
    os.environ["FLASK_APP"] = "cornflow.app"

    # Cornflow db defaults
    os.environ["DEFAULT_POSTGRES"] = "1"
    cornflow_db_conn = get_db_conn()
    os.environ["DATABASE_URL"] = cornflow_db_conn

    # Platform auth config and service users
    auth = int(os.getenv("AUTH_TYPE", AUTH_DB))
    if auth == AUTH_OID:
        oid_provider_url = os.getenv("OID_PROVIDER")
        if "microsoft" in oid_provider_url:
            oid_provider_type = OID_PROVIDER_AZURE
        else:
            oid_provider_type = OID_OTHER
        os.environ["OID_PROVIDER_TYPE"] = str(oid_provider_type)
        os.environ["OID_PROVIDER"] = oid_provider_url

    cornflow_admin_user = os.getenv("CORNFLOW_ADMIN_USER", "cornflow_admin")
    cornflow_admin_email = os.getenv(
        "CORNFLOW_ADMIN_EMAIL", "cornflow_admin@cornflow.com"
    )
    cornflow_admin_pwd = os.getenv("CORNFLOW_ADMIN_PWD", "Cornflow_admin1234")
    cornflow_service_user = os.getenv("CORNFLOW_SERVICE_USER", "service_user")
    cornflow_service_email = os.getenv(
        "CORNFLOW_SERVICE_EMAIL", "service_user@cornflow.com"
    )
    cornflow_service_pwd = os.getenv("CORNFLOW_SERVICE_PWD", "Service_user1234")

    # Cornflow logging and deployment config
    cornflow_logging = os.getenv("CORNFLOW_LOGGING", "console")
    os.environ["CORNFLOW_LOGGING"] = cornflow_logging
    open_deployment = os.getenv("OPEN_DEPLOYMENT", 1)
    os.environ["OPEN_DEPLOYMENT"] = str(open_deployment)
    user_access_all_objects = os.getenv("USER_ACCESS_ALL_OBJECTS", USER_ACCESS_ALL_OBJECTS_NO)
    os.environ["USER_ACCESS_ALL_OBJECTS"] = str(user_access_all_objects)
    default_role = int(os.getenv("DEFAULT_ROLE", PLANNER_ROLE))
    os.environ["DEFAULT_ROLE"] = str(default_role)

    # Check LDAP parameters for active directory and show message
    if auth == AUTH_LDAP:
        click.echo(
            "WARNING: Cornflow will be deployed with LDAP Authorization. "
            "Please review your ldap auth configuration."
        )

    # check database param from docker env
    if cornflow_db_conn is None:
        sys.exit("FATAL: you need to provide a postgres database for Cornflow")

    external_application = int(os.getenv("EXTERNAL_APP", 0))
    external_app_module = os.getenv("EXTERNAL_APP_MODULE")
    base_dict = {
            "environment": environment,
            "auth": auth,
            "cornflow_db_conn": cornflow_db_conn,
            "cornflow_admin_user": cornflow_admin_user,
            "cornflow_admin_email": cornflow_admin_email,
            "cornflow_admin_pwd": cornflow_admin_pwd,
            "cornflow_service_user": cornflow_service_user,
            "cornflow_service_email": cornflow_service_email,
            "cornflow_service_pwd": cornflow_service_pwd,
            "cornflow_logging": cornflow_logging,
            "open_deployment": open_deployment,
            "external_application": external_application,
            "external_app_module": external_app_module,
            "cornflow_backend": cornflow_backend,
        }
    if cornflow_backend == AIRFLOW_BACKEND:
        base_dict["airflow_user"] = airflow_user
        base_dict["airflow_pwd"] = airflow_pwd
        base_dict["airflow_url"] = airflow_url
    
    elif cornflow_backend == DATABRICKS_BACKEND:
        base_dict["databricks_url"] = databricks_url
        base_dict["databricks_auth_secret"] = databricks_auth_secret
        base_dict["databricks_token_endpoint"] = databricks_token_endpoint
        base_dict["databricks_ep_clusters"] = databricks_ep_clusters
        base_dict["databricks_client_id"] = databricks_client_id
        base_dict["databricks_health_path"] = databricks_health_path

    elif cornflow_backend == PULSE_BACKEND:
        base_dict["pulse_url"] = pulse_url

    else:
        raise Exception("Selected backend not among valid options")

    if auth == AUTH_OID:
        base_dict["oid_provider"] = oid_provider_url

    return base_dict


def _configure_logging(cornflow_logging):
    """Configures log rotation if logging to file."""
    if cornflow_logging == "file":
        try:
            conf = f"""/usr/src/app/log/*.log {{
            rotate 30
            daily
            compress
            size 20M
            postrotate
             kill -HUP $(cat {MAIN_WD}/gunicorn.pid)
            endscript}}"""
            logrotate = subprocess.run(
                f"cat > /etc/logrotate.d/cornflow <<EOF\n {conf} \nEOF",
                shell=True,
                capture_output=True,
                text=True,
            )
            if logrotate.returncode != 0:
                error(f"Error configuring logrotate: {logrotate.stderr}")
            else:
                logger.info(logrotate.stdout)
        except Exception as e:
            error(f"Exception during logrotate configuration: {e}")


def _initialize_database(app, external_app_module=None):
    """Initializes the database and runs migrations."""
    with app.app_context():
        if external_app_module:
            from importlib import import_module

            external_app_lib = import_module(external_app_module)
            migrations_path = f"{os.path.dirname(external_app_lib.__file__)}/migrations"
        else:
            migrations_path = f"{os.path.dirname(cornflow.__file__)}/migrations"

        Migrate(app=app, db=db, directory=migrations_path)
        upgrade()
        logger.info("----------------Migrations applied----------------")
        access_init_command(verbose=False)


def _create_initial_users(
    auth,
    admin_user,
    admin_email,
    admin_pwd,
    service_user,
    service_email,
    service_pwd,
):
    """Creates the initial admin and service users if using DB or OID auth."""
    if auth == AUTH_DB or auth == AUTH_OID:
        # create cornflow admin user
        create_user_with_role(
            admin_user,
            admin_email,
            admin_pwd,
            "admin",
            ADMIN_ROLE,
            verbose=True,
        )
        # create cornflow service user
        create_user_with_role(
            service_user,
            service_email,
            service_pwd,
            "serviceuser",
            SERVICE_ROLE,
            verbose=True,
        )
        # Optionally create a platform administrator (needed to manage roles
        # and unlock accounts). Only created when its credentials are
        # provided, so we do not ship a weak default that would fail the
        # password policy anyway.
        platform_admin_user = os.getenv("CORNFLOW_PLATFORM_ADMIN_USER")
        platform_admin_pwd = os.getenv("CORNFLOW_PLATFORM_ADMIN_PWD")
        platform_admin_email = os.getenv(
            "CORNFLOW_PLATFORM_ADMIN_EMAIL", "platform_admin@cornflow.com"
        )
        if platform_admin_user and platform_admin_pwd:
            create_user_with_role(
                platform_admin_user,
                platform_admin_email,
                platform_admin_pwd,
                "platform_admin",
                PLATFORM_ADMIN_ROLE,
                verbose=True,
            )
        else:
            logger.info(
                "No platform administrator created (set "
                "CORNFLOW_PLATFORM_ADMIN_USER and CORNFLOW_PLATFORM_ADMIN_PWD "
                "to create one, or run `cornflow users create platform_admin`). "
                "A platform administrator is required to manage roles and "
                "unlock accounts."
            )


def _sync_with_airflow(
    airflow_url, airflow_user, airflow_pwd, open_deployment, external_app=False
):
    """Syncs DAGs, permissions, and schemas with Airflow."""
    register_deployed_dags_command(airflow_url, airflow_user, airflow_pwd, verbose=True)
    register_dag_permissions_command(open_deployment, verbose=True)
    update_schemas_command(airflow_url, airflow_user, airflow_pwd, verbose=True)
    if external_app:
        update_dag_registry_command(
            airflow_url, airflow_user, airflow_pwd, verbose=True
        )


def _setup_external_app():
    """Performs setup steps specific to external applications."""

    os.chdir(MAIN_WD)

    if _register_key():

        prefix = "CUSTOM_SSH_"
        env_variables = {
            key: value for key, value in os.environ.items() if key.startswith(prefix)
        }
        for _, value in env_variables.items():
            _register_ssh_host(value)
    else:
        logger.info(
            "************************ NO SSH KEY TO REGISTER ************************"
        )

    # Install requirements for the external app
    pip_install_cmd = "$(command -v pip) install --user -r requirements.txt"
    click.echo(f"Running: {pip_install_cmd}")
    result = subprocess.run(pip_install_cmd, shell=True, capture_output=True, text=True)
    if result.returncode != 0:
        error(f"Error installing requirements: {result.stderr}")
    else:
        logger.info(result.stdout)
    time.sleep(5)  # Consider if this sleep is truly necessary
    sys.path.append(MAIN_WD)

    # Add .local path to sys.path so pip --user packages can be found
    local_lib_path = os.path.expanduser("~/.local/lib/python3.12/site-packages")
    if local_lib_path not in sys.path:
        sys.path.insert(0, local_lib_path)


def _start_application(external_application, environment, external_app_module=None):
    """Starts the Gunicorn server."""
    if external_application == 0:
        os.environ["GUNICORN_WORKING_DIR"] = MAIN_WD
        gunicorn_cmd = (
            "/usr/local/bin/gunicorn -c python:cornflow.gunicorn "
            f"\"cornflow.app:create_app('{environment}')\""
        )
    elif external_application == 1:
        os.environ["GUNICORN_WORKING_DIR"] = MAIN_WD
        if not external_app_module:
            raise ValueError(
                "EXTERNAL_APP_MODULE must be set for external applications"
            )
        gunicorn_cmd = (
            "/usr/local/bin/gunicorn -c python:cornflow.gunicorn "
            f"\"{external_app_module}:create_wsgi_app('{environment}')\""
        )
    else:
        raise ValueError(f"Invalid EXTERNAL_APP value: {external_application}")

    click.echo(f"Starting application with Gunicorn: {gunicorn_cmd}")
    os.system(gunicorn_cmd)


def _register_ssh_host(host):
    if host is None:
        return

    known_hosts = f"{MAIN_WD}/.ssh/known_hosts"
    ssh_config = f"{MAIN_WD}/.ssh/config"

    # ssh-keyscan the host and append its keys to known_hosts. Using an
    # argument list (no shell) so the host value cannot be used for command
    # injection, and doing the file append in Python instead of via '>>'.
    scan = subprocess.run(["ssh-keyscan", host], capture_output=True, text=True)
    if scan.returncode == 0:
        with open(known_hosts, "a") as f:
            f.write(scan.stdout)
    else:
        error(f"Error running ssh-keyscan for host {host}: {scan.stderr}")

    with open(ssh_config, "a") as f:
        f.write(f"Host {host}\n")
        f.write(f"   IdentityFile {MAIN_WD}/.ssh/id_rsa\n")


def _register_key():
    key_path = f"{MAIN_WD}/.ssh/id_rsa"
    if not os.path.isfile(key_path):
        return False
    os.chmod(key_path, 0o600)
    result = subprocess.run(["ssh-add", key_path], capture_output=True, text=True)
    if result.returncode != 0:
        error(f"Error adding ssh key: {result.stderr}")
    return True
