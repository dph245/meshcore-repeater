"""Offline conversion of MeshCore expanded Ed25519 identities (scalar || prefix)."""
import argparse
import getpass
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import warnings

from openhop_core.protocol import LocalIdentity

from .identity import _directory


def validate_key(key):
    """Accept canonical firmware-expanded keys, never seeds or seed || public."""
    if len(key) != 64:
        raise ValueError("Expected a 64-byte expanded key")
    if key[0] & 7 or key[31] & 0xC0 != 0x40:
        raise ValueError("Invalid expanded Ed25519 scalar")
    identity = LocalIdentity(key)
    if identity.get_public_key()[0] in (0, 255):
        raise ValueError("Reserved MeshCore routing prefix")
    return identity


def decode_hex(text):
    text = text.strip()
    if re.fullmatch(r"[0-9a-fA-F]{128}", text) is None:
        raise ValueError("Expected exactly 128 hexadecimal characters")
    key = bytes.fromhex(text)
    validate_key(key)
    return key


def read_private(path, limit):
    path = Path(path).expanduser().absolute()
    _directory(path.parent, create=False)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError("Input must be an owned regular file with mode 0600")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Input is too long")
    return data


def write_private(path, data):
    path = Path(path).expanduser().absolute()
    directory = _directory(path.parent, create=False)
    fd, temporary = tempfile.mkstemp(prefix=".identity-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # Publish atomically; never replace a file, symlink or concurrent writer.
        os.link(temporary, path, follow_symlinks=False)
        directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        os.unlink(temporary)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    imp = commands.add_parser("import", help="Import a hidden prompt or private hex file")
    imp.add_argument("--input", help="Hex file (0600); otherwise use a hidden prompt")
    imp.add_argument("--output", required=True)
    exp = commands.add_parser("export", help="Export a binary expanded key to a private hex file")
    exp.add_argument("--input", required=True)
    exp.add_argument("--output", required=True)
    show = commands.add_parser("show-public", help="Show only the public key")
    show.add_argument("--input", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "import":
            if args.input:
                text = read_private(args.input, 4096).decode("ascii")
            else:
                # getpass normally falls back to echoed stdin: refuse that fallback.
                with warnings.catch_warnings():
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    text = getpass.getpass("MeshCore private key (128 hex characters): ")
            key = decode_hex(text)
        else:
            key = read_private(args.input, 64)
        identity = validate_key(key)
        if args.command == "import":
            write_private(args.output, key)
        elif args.command == "export":
            write_private(args.output, (key.hex() + "\n").encode("ascii"))
        print(identity.get_public_key().hex())
    except (Exception, KeyboardInterrupt):
        # Do not interpolate exception messages, input contents or paths.
        print("Identity operation failed: check key format, file ownership/modes "
              "(directory 0700, file 0600), terminal and unused output path.", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
