"""Generate one owner key and independent worker keys, outside the checkout."""
import argparse
from getpass import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets

HOME = Path.home() / ".config/workspace-worker"


def origin(value):
    if not re.fullmatch(r"https://[a-z0-9-]+(?:\.[a-z0-9-]+)+", value):
        raise ValueError("Use an HTTPS origin without a trailing slash.")
    return value


def main():
    os.umask(0o077)
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    parser = argparse.ArgumentParser()
    parser.add_argument("role", nargs="?", choices=("generate", "pc", "hub", "hub-api"))
    role = parser.parse_args().role or input("generate / pc / hub / hub-api > ").strip()
    if role == "generate":
        folder = HOME / ("keys-" + secrets.token_hex(4))
        folder.mkdir(mode=0o700)
        with (folder / "hashes.env").open("x") as env:
            for target in ("owner", "pc", "hub"):
                key = secrets.token_urlsafe(32)
                with (folder / target).open("x") as out:
                    out.write(key + "\n")
                print(f"WORKSPACE_{target.upper()}_HASH={hashlib.sha256(key.encode()).hexdigest()}", file=env)
        print("Private files saved in", folder)
        return
    if role not in ("pc", "hub", "hub-api"):
        raise ValueError("Unknown worker type.")
    url = origin(input("Workspace HTTPS origin > ").strip())
    key = getpass("Worker key for " + role.split("-")[0] + " > ").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{43}", key):
        raise ValueError("Invalid worker key.")
    config = dict(url=url, key=key, role=role, projects={}, models={})
    if role == "hub-api":
        config["machine"] = input("Dedicated CC Hub machine ID > ").strip()
        if not re.fullmatch(r"[\w-]{1,128}", config["machine"], re.ASCII):
            raise ValueError("Invalid machine ID.")
        if input("Confirm the VM is private and not shared (yes/no) > ").strip() != "yes":
            raise SystemExit("Use a dedicated machine only.")
        config["hub_token"] = getpass("CC Hub API token > ").strip()
        if not config["hub_token"] or config["hub_token"] == key:
            raise ValueError("Use a separate CC Hub API token.")
    path = HOME / (role + ".json")
    with path.open("x") as stream:
        json.dump(config, stream, indent=2)
        stream.write("\n")
    print("Private configuration saved in", path)


if __name__ == "__main__":
    main()
