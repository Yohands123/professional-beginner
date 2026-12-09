#!/usr/bin/env python3
"""Configure a local extension checkout from its CDK deployment outputs."""

import argparse
import json
import re
from pathlib import Path


EXTENSION_DIR = Path(__file__).resolve().parents[1] / "extension"
OUTPUT_KEYS = {"ApiUrl", "AuthDomain", "UserPoolClientId", "Region", "ServiceAccountId"}
HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"


def read_config(outputs_file: Path) -> dict[str, str]:
    outputs = json.loads(outputs_file.read_text(encoding="utf-8-sig"))
    if not isinstance(outputs, dict):
        raise ValueError("Expected a CDK outputs object keyed by stack name.")

    matches = [
        stack for stack in outputs.values()
        if isinstance(stack, dict) and OUTPUT_KEYS <= stack.keys()
    ]
    if len(matches) != 1:
        raise ValueError("Expected exactly one stack with all ProfessionalBeginner outputs.")
    [stack] = matches
    if any(not isinstance(stack[key], str) for key in OUTPUT_KEYS):
        raise ValueError("ProfessionalBeginner outputs must be strings.")

    region = stack["Region"]
    if not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-[0-9]+", region):
        raise ValueError("Region must be an AWS region name.")
    region_pattern = re.escape(region)

    api = stack["ApiUrl"]
    if not re.fullmatch(rf"https://{HOST_LABEL}\.execute-api\.{region_pattern}\.amazonaws\.com/?", api):
        raise ValueError("ApiUrl must be the HTTPS API Gateway endpoint in the output region.")

    auth = stack["AuthDomain"]
    if not re.fullmatch(rf"(?:https://)?{HOST_LABEL}\.auth\.{region_pattern}\.amazoncognito\.com/?", auth):
        raise ValueError("AuthDomain must be the Cognito domain in the output region.")

    client = stack["UserPoolClientId"]
    if not re.fullmatch(r"[A-Za-z0-9_+]{1,128}", client) or client == "REPLACE":
        raise ValueError("UserPoolClientId must be a deployed Cognito client ID.")
    account = stack["ServiceAccountId"]
    if not re.fullmatch(r"[0-9]{12}", account):
        raise ValueError("ServiceAccountId must be a 12-digit AWS account ID.")

    return {
        "API_URL": api.rstrip("/"),
        "AUTH_DOMAIN": auth.removeprefix("https://").rstrip("/"),
        "CLIENT_ID": client,
        "REGION": region,
        "SERVICE_ACCOUNT_ID": account,
    }


def configure(config: dict[str, str], *, check: bool) -> None:
    manifest_path = EXTENSION_DIR / "manifest.json"
    config_path = EXTENSION_DIR / "config.js"
    manifest_text = manifest_path.read_text(encoding="utf-8-sig")
    manifest = json.loads(manifest_text)
    if not isinstance(manifest, dict):
        raise ValueError("The extension manifest must be a JSON object.")
    permissions = manifest.get("host_permissions", [])
    if not isinstance(permissions, list) or any(not isinstance(entry, str) for entry in permissions):
        raise ValueError("Manifest host_permissions must be a list of strings.")

    required = [f"{config['API_URL']}/*", f"https://{config['AUTH_DOMAIN']}/*"]
    additions = [permission for permission in required if permission not in permissions]
    config_text = (
        "// Filled in by scripts/configure_extension.py from your CDK deploy outputs.\n"
        "export const CONFIG = {\n"
        + "".join(f"  {key}: {json.dumps(value)},\n" for key, value in config.items())
        + "};\n"
    )
    config_changed = not config_path.exists() or config_path.read_text(encoding="utf-8") != config_text
    if config_changed:
        action = "Would update" if check else "Updating"
        print(f"{action} extension/config.js ({', '.join(config)}).")
        if not check:
            config_path.write_text(config_text, encoding="utf-8")
    if additions:
        action = "Would add" if check else "Adding"
        print(f"{action} to extension/manifest.json host_permissions:")
        for permission in additions:
            print(f"  {permission}")
        if not check:
            manifest["host_permissions"] = permissions + additions
            manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    if not config_changed and not additions:
        print("Extension configuration is up to date.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("outputs", type=Path, help="Path passed to cdk deploy --outputs-file.")
    parser.add_argument("--check", action="store_true", help="Preview changes without writing files.")
    args = parser.parse_args()
    try:
        configure(read_config(args.outputs), check=args.check)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Could not configure the extension: {error}\n")


if __name__ == "__main__":
    main()
