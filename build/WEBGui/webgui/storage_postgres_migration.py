"""Read-only PostgreSQL evidence and transactional direct logical migration."""

from contextlib import closing
import hashlib
import os
import re
import shutil
import subprocess

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from webgui.storage import staged_artwork_name


SOURCE_ENV = "SPLINED_MIGRATION_SOURCE_PG"
TARGET_ENV = "SPLINED_MIGRATION_TARGET_PG"
ALLOWED_OPTIONS = {
    "host", "port", "dbname", "user", "password", "sslmode", "sslrootcert",
    "sslcert", "sslkey", "connect_timeout",
}


def credentials(variable):
    values = conninfo_to_dict(os.environ.get(variable, ""))
    if not {"host", "port", "dbname", "user"} <= values.keys() or values.keys() - ALLOWED_OPTIONS:
        raise ValueError(f"{variable} requires explicit host, port, database and user")
    if "," in values["host"] or "," in values["port"]:
        raise ValueError("Migration requires one explicit PostgreSQL endpoint")
    return values


def connect(variable):
    try:
        options = credentials(variable)
        options.setdefault("connect_timeout", "10")
        return psycopg.connect(**options, options="-c default_transaction_read_only=on")
    except (TypeError, psycopg.Error):
        raise ValueError(f"Unable to open read-only migration inspection via {variable}") from None


def identity(connection):
    return list(connection.execute(
        "SELECT system_identifier::text,current_database(),"
        "(SELECT oid::text FROM pg_database WHERE datname=current_database()),"
        "current_setting('server_version_num'),pg_encoding_to_char(encoding),datcollate,datctype,"
        "datlocprovider,COALESCE(to_jsonb(pg_database)->>'datlocale',to_jsonb(pg_database)->>'daticulocale',''),"
        "pg_get_userbyid(datdba) "
        "FROM pg_control_system(),pg_database WHERE datname=current_database()"
    ).fetchone())


def require_writer_quiescence(connection):
    count = connection.execute(
        "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
        "AND pid<>pg_backend_pid() AND backend_type='client backend'"
    ).fetchone()[0]
    if count:
        raise ValueError("PostgreSQL target database still has connected clients; quiesce writers first")


def tables(connection):
    return connection.execute(
        "SELECT n.nspname,c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE c.relkind IN ('r','p') AND n.nspname NOT IN ('pg_catalog','information_schema') "
        "AND n.nspname NOT LIKE 'pg_%' ORDER BY 1,2"
    ).fetchall()


def roles(connection):
    return [list(row) for row in connection.execute(
        "SELECT DISTINCT r.rolname,r.rolsuper,r.rolinherit,r.rolcreaterole,r.rolcreatedb,r.rolcanlogin,"
        "r.rolreplication,r.rolbypassrls FROM pg_roles r WHERE r.oid IN ("
        "SELECT refobjid FROM pg_shdepend WHERE refclassid='pg_authid'::regclass "
        "AND dbid=(SELECT oid FROM pg_database WHERE datname=current_database()) UNION "
        "SELECT datdba FROM pg_database WHERE datname=current_database()) ORDER BY 1"
    )]


def target_roles(connection, required):
    existing = {
        row[0]: list(row) for row in connection.execute(
            "SELECT rolname,rolsuper,rolinherit,rolcreaterole,rolcreatedb,rolcanlogin,"
            "rolreplication,rolbypassrls FROM pg_roles WHERE rolname=ANY(%s)",
            ([row[0] for row in required],),
        )
    }
    if any(existing.get(row[0]) != row for row in required):
        raise ValueError("Provision matching PostgreSQL roles and privileges on the isolated destination")


def evidence(connection, catalog):
    connection.execute("SET LOCAL TIME ZONE 'UTC'")
    connection.execute("SET LOCAL DateStyle TO 'ISO, YMD'")
    result = {}
    for namespace, table in catalog:
        name = sql.Identifier(namespace, table)
        digest = hashlib.sha256()
        statement = sql.SQL(
            'COPY (SELECT body FROM (SELECT row_to_json(t)::text AS body FROM {} t) rows ORDER BY body COLLATE "C") TO STDOUT'
        ).format(name)
        with connection.cursor().copy(statement) as query:
            for body in query:
                digest.update(body)
        count = connection.execute(sql.SQL("SELECT count(*) FROM {}").format(name)).fetchone()[0]
        result[f"{namespace}.{table}"] = {"rows": count, "sha256": digest.hexdigest()}
    return result


def inspect_source(connection):
    connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    source = identity(connection)
    schema = tables(connection)
    if not {("public", table) for table in ("artists", "albums", "tracks", "web_jobs")} <= set(schema):
        raise ValueError("Source PostgreSQL schema is incompatible")
    artifacts = {}
    for job, payload in connection.execute(
        "SELECT id::text,payload FROM public.web_jobs WHERE kind='embed-album' "
        "AND state NOT IN ('done','cancelled') ORDER BY id"
    ):
        for field, hash_field in (("prepared_file", "sha256"), ("cover_file", "cover_sha256")):
            if field == "cover_file" and not payload.get(field):
                continue
            try:
                name = staged_artwork_name(payload.get(field) or "")
                digest = payload.get(hash_field) or ""
                if not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise ValueError("Invalid digest")
            except (TypeError, ValueError):
                raise ValueError(f"WebGUI job {job} contains an unsupported staged artwork reference") from None
            artifact = artifacts.setdefault(name, {"sha256": digest, "jobs": []})
            if artifact["sha256"] != digest:
                raise ValueError(f"WebGUI job {job} conflicts with another staged artwork digest")
            artifact["jobs"].append(job)
    extensions = [list(row) for row in connection.execute(
        "SELECT extname,extversion FROM pg_extension ORDER BY extname"
    )]
    return source, roles(connection), extensions, evidence(connection, schema), artifacts


def targets(source, target, expected):
    if source[:3] == target[:3] or source[0] == target[0]:
        raise ValueError("PostgreSQL migration requires an independently initialized destination cluster")
    if target[1] != expected or source[1] == target[1]:
        raise ValueError("PostgreSQL target does not match the distinct reviewed database name")
    if int(source[3]) // 10000 != int(target[3]) // 10000 or source[4:] != target[4:]:
        raise ValueError("PostgreSQL versions, encodings, locale settings and database owners must match")


def verify_extensions(connection, required):
    available = set(connection.execute(
        "SELECT name,version FROM pg_available_extension_versions"
    ).fetchall())
    if any(tuple(extension) not in available for extension in required):
        raise ValueError("Destination is missing compatible PostgreSQL extensions")


def display_identity(variable, identity):
    options = credentials(variable)
    return f"{options['host']}:{options['port']}/{identity[1]}"


def review(plan):
    try:
        with closing(connect(SOURCE_ENV)) as origin:
            source, required_roles, extensions, rows, artifacts = inspect_source(origin)
        expected_database = plan["target_database"]
        if plan.get("unprovisioned_target"):
            endpoint = plan["target_endpoint"]
            if (not re.fullmatch(r"[A-Za-z0-9.-]+:[0-9]{1,5}", endpoint)
                    or not 0 < int(endpoint.rsplit(":", 1)[1]) <= 65535
                    or not re.fullmatch(r"[a-z_][a-z0-9_]*", expected_database)
                    or expected_database == source[1]):
                raise ValueError("Specify a valid isolated PostgreSQL destination endpoint and distinct database")
            display_target, target, status = f"{endpoint}/{expected_database}", None, "unprovisioned"
        else:
            with closing(connect(TARGET_ENV)) as destination:
                target = identity(destination)
                targets(source, target, expected_database)
                target_roles(destination, required_roles)
                verify_extensions(destination, extensions)
                present = tables(destination)
                status = "absent" if not present else "identical" if evidence(destination, present) == rows else "conflict"
            display_target = display_identity(TARGET_ENV, target)
        return {
            "source": display_identity(SOURCE_ENV, source), "source_identity": source,
            "destination": display_target, "destination_identity": target,
            "purpose": "pgdata", "kind": "postgres", "engine_group": True, "client": "webgui",
            "disposition": "COPY", "reason": "Direct logical migration into a distinct PostgreSQL instance",
            "destination_state": status,
            **({"limitation": "Destination has not been provisioned. Apply requires its independently verified "
                              "system identifier and rechecks the reviewed endpoint and compatibility."}
               if target is None else {}),
            "writers": "Stop application writers and workers. Keep both isolated PostgreSQL instances available.",
            "roles": required_roles, "extensions": extensions, "database": rows, "artwork": artifacts,
        }, artifacts
    except psycopg.Error:
        raise ValueError("PostgreSQL inspection failed; check permissions, schema and server availability") from None


def revalidate(entry):
    checked, _ = review({"target_database": entry["destination_identity"][1]})
    for key in ("source", "destination", "source_identity", "destination_identity",
                "roles", "extensions", "database", "artwork"):
        if checked[key] != entry[key]:
            raise ValueError(f"Reviewed PostgreSQL state changed: {key}")
    if checked["destination_state"] == "conflict":
        raise ValueError("PostgreSQL destination contains differing state")
    with closing(connect(SOURCE_ENV)) as origin, closing(connect(TARGET_ENV)) as destination:
        require_writer_quiescence(origin)
        require_writer_quiescence(destination)
    return checked["destination_state"]


def bind_target(entry, system_id):
    if entry["destination_identity"] is not None:
        if system_id and entry["destination_identity"][0] != system_id:
            raise ValueError("PostgreSQL system identifier differs from the reviewed target")
        return entry
    if not re.fullmatch(r"[0-9]+", system_id or ""):
        raise ValueError("Apply requires the independently verified PostgreSQL target system identifier")
    with closing(connect(TARGET_ENV)) as destination:
        target = identity(destination)
    if (target[0] != system_id or target[0] == entry["source_identity"][0]
            or display_identity(TARGET_ENV, target) != entry["destination"]):
        raise ValueError("PostgreSQL target identity or endpoint differs from the reviewed target")
    return {**entry, "destination_identity": target}


def command_environment(variable):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    for key, value in credentials(variable).items():
        environment["PGDATABASE" if key == "dbname" else "PG" + key.upper()] = value
    return environment


def apply_postgres(entry):
    if revalidate(entry) == "identical":
        return "identical", entry["database"]
    for binary in ("pg_dump", "psql"):
        if not shutil.which(binary):
            raise ValueError(f"Install a compatible {binary} client before applying")
    source_env = command_environment(SOURCE_ENV)
    source_env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    target_env = command_environment(TARGET_ENV)
    with closing(connect(SOURCE_ENV)) as origin, closing(connect(TARGET_ENV)) as inspection:
        origin.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        snapshot = origin.execute("SELECT pg_export_snapshot()").fetchone()[0]
        if identity(origin) != entry["source_identity"] or identity(inspection) != entry["destination_identity"]:
            raise ValueError("PostgreSQL migration connection changed")
        if evidence(origin, tables(origin)) != entry["database"] or tables(inspection):
            raise ValueError("PostgreSQL changed after migration preflight")
        # psql receives COMMIT only after pg_dump succeeds. A failed or
        # interrupted transfer closes the connection with an open transaction.
        # Do not print utility errors, which can contain connection information.
        with subprocess.Popen(
            ["pg_dump", "--no-password", "--quote-all-identifiers", "--snapshot", snapshot],
            env=source_env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as dump, subprocess.Popen(
            ["psql", "-X", "--no-password", "--set=ON_ERROR_STOP=1", "--file=-"],
            env=target_env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ) as restore:
            try:
                restore.stdin.write(b"BEGIN;\n")
                check = sql.SQL(
                    "DO $$ BEGIN IF current_database()<>{} OR "
                    "(SELECT system_identifier::text FROM pg_control_system())<>{} THEN "
                    "RAISE EXCEPTION 'Migration target identity changed'; END IF; END $$;\n"
                ).format(sql.Literal(entry["destination_identity"][1]),
                         sql.Literal(entry["destination_identity"][0]))
                restore.stdin.write(check.as_string(inspection).encode())
                shutil.copyfileobj(dump.stdout, restore.stdin)
                if dump.wait():
                    raise ValueError("PostgreSQL export failed; destination transaction rolled back")
                restore.stdin.write(b"\nCOMMIT;\n")
                restore.stdin.close()
                if restore.wait():
                    raise ValueError("PostgreSQL destination transaction failed")
            finally:
                if dump.poll() is None:
                    dump.terminate()
                if not restore.stdin.closed:
                    restore.stdin.close()
    if revalidate(entry) != "identical":
        raise ValueError("PostgreSQL destination evidence differs after restore")
    return "copied", entry["database"]
