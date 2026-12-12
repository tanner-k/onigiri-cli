"""Service configuration without importing FastMCP or evaluating shell syntax."""
from dataclasses import dataclass, field
import ipaddress
import os
from pathlib import Path
import re
import stat

KEYS = frozenset({
    "ONIGIRI_MCP_GITHUB_CLIENT_ID", "ONIGIRI_MCP_GITHUB_CLIENT_SECRET",
    "ONIGIRI_MCP_OWNER_ID", "ONIGIRI_MCP_PUBLIC_HOST", "ONIGIRI_MCP_JWT_SIGNING_KEY",
    "ONIGIRI_HOME", "FASTMCP_HOME",
})


class ConfigurationError(ValueError):
    """A fixed diagnostic that never includes configuration values."""


@dataclass(frozen=True, slots=True)
class Settings:
    store_path: Path
    auth_home: Path
    owner_id: str
    public_host: str
    client_id: str = field(repr=False)
    client_secret: str = field(repr=False)
    jwt_signing_key: str = field(repr=False)


def private_file(path: Path, *, create: bool = False) -> int:
    """Open relative to a checked private directory, refusing symlinks."""
    if not path.is_absolute():
        raise ConfigurationError("Service file paths must be absolute.")
    parent_fd = None
    fd = None
    try:
        parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        parent = os.fstat(parent_fd)
        if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) != 0o700:
            raise ConfigurationError("Service files require a current-user directory with mode 0700.")
        flags = os.O_NOFOLLOW | os.O_NONBLOCK | (os.O_WRONLY | os.O_APPEND | os.O_CREAT if create else os.O_RDONLY)
        fd = os.open(path.name, flags, 0o600, dir_fd=parent_fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise ConfigurationError("Service files must be current-user regular files with mode 0600.")
        result, fd = fd, None
        return result
    except OSError:
        raise ConfigurationError("Cannot open the protected service file.") from None
    finally:
        if fd is not None:
            os.close(fd)
        if parent_fd is not None:
            os.close(parent_fd)


def load_settings(env_file: Path) -> Settings:
    try:
        with os.fdopen(private_file(env_file), encoding="utf-8") as source:
            text = source.read(16385)
    except (OSError, UnicodeError):
        raise ConfigurationError("Cannot read the protected environment file.") from None
    if len(text) > 16384:
        raise ConfigurationError("The environment file exceeds 16 KiB.")
    values = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or key not in KEYS or key in values:
            raise ConfigurationError("Use each required KEY=value once; unknown keys and shell syntax are not allowed.")
        if not value or value != value.strip() or any(char in value for char in "$`\\\"'\x00"):
            raise ConfigurationError("Environment values must be nonempty literals without shell syntax or surrounding whitespace.")
        values[key] = value
    if values.keys() != KEYS:
        raise ConfigurationError("The environment file must contain all seven required service settings.")

    owner = values["ONIGIRI_MCP_OWNER_ID"]
    if not re.fullmatch(r"[1-9][0-9]*", owner):
        raise ConfigurationError("ONIGIRI_MCP_OWNER_ID must be a positive numeric GitHub ID.")
    host = values["ONIGIRI_MCP_PUBLIC_HOST"]
    labels = host.split(".")
    if len(host) > 253 or len(labels) < 2 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels):
        raise ConfigurationError("ONIGIRI_MCP_PUBLIC_HOST must be a lowercase public DNS hostname without a scheme, port, or path.")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ConfigurationError("ONIGIRI_MCP_PUBLIC_HOST must be a DNS hostname, not an IP address.")
    for key in ("ONIGIRI_MCP_GITHUB_CLIENT_ID", "ONIGIRI_MCP_GITHUB_CLIENT_SECRET"):
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,256}", values[key]):
            raise ConfigurationError("GitHub OAuth credentials have an invalid format.")
    signing_key = values["ONIGIRI_MCP_JWT_SIGNING_KEY"]
    if not re.fullmatch(r"[0-9a-fA-F]{64}", signing_key):
        raise ConfigurationError("ONIGIRI_MCP_JWT_SIGNING_KEY must be 32 random bytes encoded as 64 hexadecimal characters.")
    home, auth_home = Path(values["ONIGIRI_HOME"]), Path(values["FASTMCP_HOME"])
    if not home.is_absolute() or not auth_home.is_absolute():
        raise ConfigurationError("ONIGIRI_HOME and FASTMCP_HOME must be explicit absolute paths.")
    store_path = home / "onigiri.db"
    if not home.is_dir() or not store_path.is_file():
        raise ConfigurationError("ONIGIRI_HOME must contain an existing onigiri.db; the service never creates a store.")
    if auth_home.resolve() == home.resolve():
        raise ConfigurationError("FASTMCP_HOME must be a dedicated directory separate from ONIGIRI_HOME.")
    return Settings(store_path, auth_home, owner, host,
                    values["ONIGIRI_MCP_GITHUB_CLIENT_ID"], values["ONIGIRI_MCP_GITHUB_CLIENT_SECRET"], signing_key)


def prepare_runtime(settings: Settings) -> None:
    os.umask(0o077)
    try:
        settings.auth_home.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = settings.auth_home.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ConfigurationError("FASTMCP_HOME must be a current-user directory with mode 0700, not a symlink.")
    except OSError:
        raise ConfigurationError("Cannot prepare the private FASTMCP_HOME directory.") from None
    os.environ["FASTMCP_HOME"] = str(settings.auth_home)
    os.environ["FASTMCP_DEBUG"] = "false"
    os.environ["FASTMCP_LOG_LEVEL"] = "CRITICAL"
    os.environ["FASTMCP_LOG_ENABLED"] = "false"
    os.environ["FASTMCP_ENABLE_RICH_TRACEBACKS"] = "false"
    os.environ["FASTMCP_SHOW_SERVER_BANNER"] = "false"
