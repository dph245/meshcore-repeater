"""Local seed storage; no key material is formatted or logged."""
import os
from pathlib import Path
import stat
import tempfile

from openhop_core.protocol import LocalIdentity


def _directory(path, *, create=True):
    path = Path(path).expanduser().absolute()
    # Reject symlinks in every existing path component.
    for component in (path, *path.parents):
        if component.is_symlink():
            raise ValueError("Identity path must not contain symlinks")
    if create:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.stat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError("Identity directory must be owned by this user with mode 0700")
    return path


def load_identity(path):
    path = Path(path).expanduser().absolute()
    _directory(path.parent, create=False)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError("Identity must be a private, owned regular file with mode 0600")
        seed = stream.read(65)
    if len(seed) not in (32, 64):
        raise ValueError("Invalid identity key length")
    try:
        identity = LocalIdentity(seed)
    except Exception:
        raise ValueError("Invalid identity key") from None
    if identity.get_public_key()[0] in (0, 255):
        raise ValueError("Identity has a reserved routing prefix")
    return identity


def create_identity(path):
    path = Path(path).expanduser().absolute()
    directory = _directory(path.parent)
    identity = LocalIdentity()
    fd, temporary = tempfile.mkstemp(prefix=".identity-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(identity.get_signing_key_bytes())
            stream.flush()
            os.fsync(stream.fileno())
        # Atomic publication without replacing an existing identity, even on races.
        os.link(temporary, path, follow_symlinks=False)
        os.unlink(temporary)
        directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return identity
