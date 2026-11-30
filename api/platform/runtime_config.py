"""Generate and launch scope-specific runtime secrets without printing their values."""

from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import warnings
from uuid import UUID
from tempfile import NamedTemporaryFile

from sqlalchemy import text

from .provisioning import ADMIN_ENV, ROOT, RUNTIME_ROLES, ProvisioningError, connect, connection_url, endpoint, error_code, revision, role_name, table_status, transport_username
from .readiness import PROFILES, ANALYTICAL_PROFILES, configuration_scope, database_environment_name, check_keys, READY

ACCESS_FILE = "administration.json"
KEY_PREFIX = "OELP_ANALYTICAL_SIGNING_KEY_V"
ACTIVE = "OELP_ANALYTICAL_CURRENT_KEY_VERSION"
EXPLICIT_ROLES = {*RUNTIME_ROLES, "MIGRATION_DATABASE_URL"}
VERSION = re.compile(r"v[1-9][0-9]*")
STORAGE_SECRETS_FILE = "OELP_STORAGE_SECRETS_FILE"
STORAGE_PROFILES = {"web", "worker", "operator", "maintenance"}


def _private_directory(path):
    path.mkdir(mode=0o700, parents=False, exist_ok=True)
    info = path.lstat()
    if os.name == "nt":
        if (not stat.S_ISDIR(info.st_mode)
            or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ProvisioningError("PRIVATE_SECRET_DIRECTORY_REQUIRED")
        return path
    if os.name != "posix":
        raise ProvisioningError("PRIVATE_BUNDLE_REQUIRES_POSIX_OR_DPAPI")
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ProvisioningError("PRIVATE_SECRET_DIRECTORY_REQUIRED")
    return path


def read_private(path):
    _private_directory(path.parent)
    if os.name == "nt":
        from .windows_secrets import unseal

        properties = path.lstat()
        if (not stat.S_ISREG(properties.st_mode) or properties.st_size > 100_000
            or properties.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ProvisioningError("PRIVATE_SECRET_FILE_REQUIRED")
        with path.open("rb") as stream:
            payload = stream.read(100_001)
        if len(payload) > 100_000:
            raise ProvisioningError("PRIVATE_SECRET_FILE_REQUIRED")
        result = json.loads(unseal(payload))
    else:
        with os.fdopen(os.open(path, os.O_RDONLY|os.O_NOFOLLOW),"rb") as stream:
            properties = os.fstat(stream.fileno())
            if (not stat.S_ISREG(properties.st_mode) or properties.st_uid != os.geteuid()
                or properties.st_mode & 0o077 or properties.st_size>100_000):
                raise ProvisioningError("PRIVATE_SECRET_FILE_REQUIRED")
            result = json.load(stream)
    if not isinstance(result,dict) or any(not isinstance(k,str) or not isinstance(v,str) for k,v in result.items()):
        raise ProvisioningError("INVALID_SECRET_BUNDLE")
    return result


def write_private(path, payload):
    _private_directory(path.parent)
    serialized = json.dumps(payload, sort_keys=True).encode()
    if os.name == "nt":
        from .windows_secrets import seal

        serialized = seal(serialized)
    with NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(serialized)
        stream.flush()
        os.fsync(stream.fileno())
    try:
        # The destination is immutable. A concurrent or interrupted run can reuse it.
        try:
            os.link(temporary,path)
        except FileExistsError:
            if read_private(path)!=payload:
                raise ProvisioningError("EXISTING_SECRET_BUNDLE_DIFFERS") from None
        if os.name == "posix":
            directory = os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        temporary.unlink(missing_ok=True)


def _split_profiles(directory, bundle):
    for profile, names in PROFILES.items():
        selected = {name:bundle[name] for name in names}
        if profile in ANALYTICAL_PROFILES:
            selected.update({key:value for key,value in bundle.items() if key==ACTIVE or key.startswith(KEY_PREFIX)})
        if profile=="web" or (profile in ANALYTICAL_PROFILES and bundle.get("OELP_REQUIRED_ANALYTICAL_KEY_VERSIONS","").find("legacy-session-secret")>=0):
            selected["SESSION_SECRET"] = bundle["SESSION_SECRET"]
        if profile in ANALYTICAL_PROFILES and "OELP_REQUIRED_ANALYTICAL_KEY_VERSIONS" in bundle:
            selected["OELP_REQUIRED_ANALYTICAL_KEY_VERSIONS"]=bundle["OELP_REQUIRED_ANALYTICAL_KEY_VERSIONS"]
        write_private(directory/f"{profile}.json",selected)


def prepare_new(directory):
    directory = _private_directory(directory)
    sealed = directory/ACCESS_FILE
    if sealed.exists():
        bundle = read_private(sealed)
        # Replay a partially delivered bundle, with no key/password regeneration.
    else:
        with connect(ADMIN_ENV) as conn,conn.begin():
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            if revision(conn) is not None or table_status(conn):
                raise ProvisioningError("EXISTING_DATABASE_SECRETS_MUST_BE_PRESERVED")
            existing = conn.scalar(text("SELECT count(*) FROM pg_roles WHERE rolname = ANY(:roles)"),
                                   {"roles":[*RUNTIME_ROLES.values(),role_name()]})
            if existing:
                raise ProvisioningError("EXISTING_ROLE_SECRETS_MUST_BE_PRESERVED")
        if any(os.getenv(name) for name in {*EXPLICIT_ROLES,"SESSION_SECRET",ACTIVE}) or any(
            value for name,value in os.environ.items() if name.startswith(KEY_PREFIX)):
            raise ProvisioningError("EXISTING_ENVIRONMENT_SECRETS_MUST_BE_PRESERVED")
        root = connection_url(ADMIN_ENV)
        bundle = {}
        for variable,role in {**RUNTIME_ROLES,"MIGRATION_DATABASE_URL":role_name()}.items():
            created = root.set(username=transport_username(role),password=secrets.token_urlsafe(48))
            bundle[variable]=created.render_as_string(hide_password=False)
        bundle.update({"SESSION_SECRET":secrets.token_urlsafe(48), ACTIVE:"v1",f"{KEY_PREFIX}1":secrets.token_urlsafe(48)})
        write_private(sealed,bundle)
    _split_profiles(directory,bundle)
    return "PRIVATE_ROLE_AND_RUNTIME_BUNDLES_READY"


def prepare_existing(directory):
    directory = _private_directory(directory)
    sealed = directory/ACCESS_FILE
    if sealed.exists():
        bundle = read_private(sealed)
    else:
        if len(os.getenv("SESSION_SECRET","").encode())<32 or check_keys()["status"]!=READY:
            raise ProvisioningError("PRESERVE_EXISTING_SESSION_AND_SIGNING_SECRETS")
        root=connection_url(ADMIN_ENV)
        bundle = {"SESSION_SECRET":os.environ["SESSION_SECRET"],ACTIVE:os.environ[ACTIVE]}
        bundle.update({key:value for key,value in os.environ.items() if key.startswith(KEY_PREFIX)
                       or key=="OELP_REQUIRED_ANALYTICAL_KEY_VERSIONS"})
        roles = {**RUNTIME_ROLES,"MIGRATION_DATABASE_URL":role_name()}
        with connect(ADMIN_ENV) as conn,conn.begin():
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            present = set(conn.scalars(text("SELECT rolname FROM pg_roles WHERE rolname=ANY(:roles)"),
                                       {"roles":list(roles.values())}).all())
        for variable,role in roles.items():
            if os.getenv(variable):
                url = connection_url(variable)
                if url.username!=transport_username(role):
                    raise ProvisioningError("PROVISIONING_ROLE_URL_MISMATCH")
                if endpoint(url)!=endpoint(root):
                    raise ProvisioningError("PROVISIONING_DIRECT_ENDPOINT_MISMATCH")
            elif role in present:
                raise ProvisioningError(f"MISSING_EXISTING_{variable}")
            else:
                url=root.set(username=transport_username(role),password=secrets.token_urlsafe(48))
            bundle[variable]=url.render_as_string(hide_password=False)
        write_private(sealed,bundle)
    _split_profiles(directory,bundle)
    return "PRIVATE_EXISTING_INSTALLATION_BUNDLES_READY"


def prepare_rotation(directory, version):
    if not VERSION.fullmatch(version) or not VERSION.fullmatch(os.getenv(ACTIVE,"")):
        raise ProvisioningError("INVALID_ACTIVE_OR_NEXT_KEY_VERSION")
    if int(version[1:])<=int(os.environ[ACTIVE][1:]):
        raise ProvisioningError("NEXT_KEY_VERSION_MUST_ADVANCE")
    name = KEY_PREFIX+version[1:]
    path = _private_directory(directory)/f"rotation-{version}.json"
    if os.getenv(name):
        raise ProvisioningError("NEXT_KEY_IS_ALREADY_INSTALLED")
    if path.exists():
        if set(read_private(path))!={name}:
            raise ProvisioningError("ROTATION_BUNDLE_MISMATCH")
    else:
        write_private(path,{name:secrets.token_urlsafe(48)})
    return "PRIVATE_ROTATION_BUNDLE_READY_ACTIVATION_PENDING"


def scoped_environment(profile, supplied=None):
    from .storage import STORAGE_CREDENTIAL_ENV

    allowed = set(PROFILES[profile]) if profile in PROFILES else EXPLICIT_ROLES|{ADMIN_ENV}
    storage_scope = profile in STORAGE_PROFILES and os.getenv("OELP_STORAGE_PROVIDER") == "supabase-s3"
    env = {}
    for key,value in os.environ.items():
        if key in {"OELP_SMOKE_USERNAME","OELP_SMOKE_PASSWORD", STORAGE_SECRETS_FILE}:
            continue
        if database_environment_name(key) and key not in allowed:
            continue
        if key in STORAGE_CREDENTIAL_ENV and not storage_scope:
            continue
        if (key=="SESSION_SECRET" or key.startswith(KEY_PREFIX) or key==ACTIVE
            or key=="OELP_REQUIRED_ANALYTICAL_KEY_VERSIONS"):
            if profile not in ANALYTICAL_PROFILES or (key=="SESSION_SECRET" and profile!="web"
                and "legacy-session-secret" not in os.getenv("OELP_REQUIRED_ANALYTICAL_KEY_VERSIONS","").split()):
                continue
        env[key]=value
    if supplied:
        permitted = allowed | ({ACTIVE,"SESSION_SECRET","OELP_REQUIRED_ANALYTICAL_KEY_VERSIONS"} if profile in ANALYTICAL_PROFILES else set())
        env.update({key:value for key,value in supplied.items() if key in permitted
                    or (profile in ANALYTICAL_PROFILES and key.startswith(KEY_PREFIX))})
    if storage_scope and (binding := os.getenv(STORAGE_SECRETS_FILE)):
        binding_path = Path(binding)
        check_storage_bundle_path(binding_path)
        credentials = read_private(binding_path)
        if set(credentials) != STORAGE_CREDENTIAL_ENV or not all(credentials.values()):
            raise ProvisioningError("STORAGE_SECRETS_PAIR_REQUIRED")
        if any(env.get(key) and env[key] != value for key, value in credentials.items()):
            raise ProvisioningError("STORAGE_SECRETS_CONFLICT")
        env.update(credentials)
    return env


def check_storage_bundle_path(path):
    if not path.is_absolute():
        raise ProvisioningError("STORAGE_SECRETS_ABSOLUTE_PATH_REQUIRED")
    if path.resolve().is_relative_to(ROOT.resolve()):
        raise ProvisioningError("STORAGE_SECRETS_MUST_BE_OUTSIDE_CHECKOUT")


def seal_storage(path):
    from .storage import STORAGE_CREDENTIAL_ENV

    check_storage_bundle_path(path)
    credentials = {}
    for key in sorted(STORAGE_CREDENTIAL_ENV):
        value = os.getenv(key)
        if not value and sys.stdin.isatty():
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                value = getpass.getpass(f"{key}: ")
        if not value or not value.isascii() or any(character.isspace() for character in value):
            raise ProvisioningError("STORAGE_SECRETS_PAIR_REQUIRED")
        credentials[key] = value
    write_private(path, credentials)
    return "PRIVATE_STORAGE_PAIR_SEALED"


def _start_python(arguments, environment):
    executable = sys.executable
    if os.name != "posix":
        # Windows cannot replace the process image reliably in every host shell.
        raise SystemExit(subprocess.run([executable,*arguments],env=environment,check=False).returncode)
    os.execve(executable,[executable,*arguments],environment)


def launch(profile, command, private_dir=None):
    name = ACCESS_FILE if profile=="administration" else f"{profile}.json"
    supplied = read_private(private_dir/name) if private_dir else None
    env = scoped_environment(profile,supplied)
    _start_python(command,env)


def serve(profile, private_dir):
    command = ["-m","api.platform.runtime_config","verify-and-start",profile]
    launch(profile, command, private_dir)


def verified_start(profile):
    if configuration_scope(profile):
        raise ProvisioningError("PRIVILEGED_CREDENTIAL_INHERITANCE")
    if check_keys()["status"]!=READY:
        raise ProvisioningError("ANALYTICAL_SIGNING_CONFIGURATION_INCOMPLETE")
    if profile=="web" and len(os.getenv("SESSION_SECRET","").encode())<32:
        raise ProvisioningError("SESSION_SECRET_MISSING_OR_SHORT")
    from .readiness import check_database
    check_database(PROFILES[profile][0])
    from .storage import LOOPBACK_HOSTS, _client
    bind = os.getenv("OELP_BIND_HOST", "0.0.0.0")
    provider = os.getenv("OELP_STORAGE_PROVIDER", "replit")
    private_staging = os.getenv("OELP_PRIVATE_STAGING") == "1"
    if (provider == "filesystem" or private_staging) and bind not in LOOPBACK_HOSTS:
        raise ProvisioningError("PRIVATE_STAGING_REQUIRES_LOOPBACK_BIND")
    _client()
    if provider == "supabase-s3":
        from .readiness import storage_smoke
        storage_smoke()

    env = dict(os.environ, OELP_HOSTED_MODE="1")
    args = (["-m", "uvicorn", "api.main:app", "--host", bind, "--port", env.get("PORT", "5000"), "--proxy-headers"]
            if profile=="web" else ["-m","api.platform.worker"])
    _start_python(args,env)


def key_history(workspace,owner):
    from .analytical_keys import active_key_version, signing_key
    from .database import database_session
    from .models import Membership, Phase10IngestionWorkflow, Phase10ResultIndex

    if configuration_scope("web"):
        raise ProvisioningError("PRIVILEGED_CREDENTIAL_INHERITANCE")
    scope=dict(user_id=str(owner),workspace_id=str(workspace))
    from sqlalchemy import select
    with database_session(**scope) as db:
        role = db.scalar(select(Membership.role).where(
            Membership.workspace_id==workspace,Membership.user_id==owner))
        if role!="owner":
            raise ProvisioningError("WORKSPACE_OWNER_REQUIRED")
        found=set()
        for table in (Phase10IngestionWorkflow,Phase10ResultIndex):
            found.update(db.scalars(select(table.signing_key_version).where(table.workspace_id==workspace).distinct()).all())
    missing=[]
    for version in sorted(found):
        try:
            signing_key(version)
        except Exception:
            if version=="legacy-session-secret" or VERSION.fullmatch(version):
                missing.append(version)
            else:
                raise ProvisioningError("UNKNOWN_STORED_SIGNING_VERSION") from None
    return {"status":"VERIFIED_READY" if not missing else "MISSING_CONFIGURATION",
            "active_version":active_key_version(),"historical_versions":sorted(found),"missing_versions":missing}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="action",required=True)
    for name in ("prepare-new","prepare-existing","prepare-rotation"):
        command=commands.add_parser(name)
        command.add_argument("--private-dir",type=Path,required=True)
        if name=="prepare-new":
            command.add_argument("--new-install",action="store_true",required=True)
        elif name=="prepare-existing":
            command.add_argument("--backup-verified",action="store_true",required=True)
        else:
            command.add_argument("--next-version",required=True)
    run=commands.add_parser("run")
    run.add_argument("profile",choices=[*PROFILES,"administration"])
    run.add_argument("--private-dir",type=Path)
    run.add_argument("command",nargs="+")
    storage=commands.add_parser("seal-storage")
    storage.add_argument("--output",type=Path,required=True)
    safe=commands.add_parser("serve")
    safe.add_argument("profile",choices=["web","worker"])
    safe.add_argument("--private-dir",type=Path)
    history=commands.add_parser("key-history")
    history.add_argument("--workspace",type=UUID,required=True)
    history.add_argument("--owner",type=UUID,required=True)
    internal=commands.add_parser("verify-and-start")
    internal.add_argument("profile",choices=["web","worker"])
    try:
        args=parser.parse_args(argv)
        if args.action=="prepare-new":
            status=prepare_new(args.private_dir)
        elif args.action=="prepare-existing":
            status=prepare_existing(args.private_dir)
        elif args.action=="prepare-rotation":
            status=prepare_rotation(args.private_dir,args.next_version)
        elif args.action=="seal-storage":
            status=seal_storage(args.output)
        elif args.action=="run":
            launch(args.profile,args.command,args.private_dir)
        elif args.action=="key-history":
            result=key_history(args.workspace,args.owner)
            print(json.dumps(result,sort_keys=True))
            return 0 if result["status"]=="VERIFIED_READY" else 2
        elif args.action=="serve":
            serve(args.profile,args.private_dir)
        else:
            verified_start(args.profile)
        print(json.dumps({"status":"VERIFIED_READY","code":status},sort_keys=True))
        return 0
    except Exception as exc:
        print(json.dumps({"status":"REQUIRES_AUTHORIZED_ACTION","code":error_code(exc)},sort_keys=True))
        return 2


if __name__=="__main__":
    raise SystemExit(main())
