"""Optional Home Assistant REST client. Only explicit, single-entity commands."""
import http.client
import json
import re
from urllib.parse import urlsplit

import secure
import settings

SWITCHES = {"light", "switch", "fan", "input_boolean"}
RUN = {"scene", "script"}
READ = SWITCHES | RUN | {"sensor", "binary_sensor"}
LIMIT = 8 * 1024 * 1024


def request(url, token, path, data=None):
    try:
        target = urlsplit(url)
        if (not target.hostname or target.username is not None or target.path not in ("", "/")
                or target.query or target.fragment or "\\" in url):
            raise ValueError
        if target.scheme == "https":
            conn = http.client.HTTPSConnection(target.hostname, target.port, timeout=8, context=secure.context())
        elif target.scheme == "http" and target.hostname in ("127.0.0.1", "::1", "localhost"):
            conn = http.client.HTTPConnection(target.hostname, target.port, timeout=8)
        else:
            raise ValueError

    except ValueError:
        raise ValueError("Use a Home Assistant HTTPS base URL or HTTP on localhost.") from None
    try:
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        conn.request("GET" if data is None else "POST", "/api/" + path,
                     None if data is None else json.dumps(data), headers)
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise RuntimeError(f"Home Assistant returned HTTP {response.status}. Check the URL and access.")
        if data is None:
            raw = response.read(LIMIT + 1)
            if len(raw) > LIMIT:
                raise RuntimeError("Home Assistant returned too much data.")
            return json.loads(raw)
    except (OSError, http.client.HTTPException, ValueError):
        raise RuntimeError("Home Assistant connection failed. Check the device before retrying.") from None
    finally:
        conn.close()


def execute(args, ask, check):
    url, token = settings.home_connection()
    if not url or not token:
        return "Home Assistant is not set up. Set GHOST_HOME_URL and GHOST_HOME_TOKEN before starting Ghost."
    action = args["action"]
    entity = args.get("entity_id", "")
    if action == "list":
        rows = request(url, token, "states")
        if not isinstance(rows, list):
            raise ValueError("Expected a list of Home Assistant states.")
        result = []
        for row in rows:
            key = row.get("entity_id", "")
            if key.partition(".")[0] in READ and entity.lower() in key.lower():
                result.append([key, str(row.get("state", ""))[:100]])
        return json.dumps(result[:100]) + (" (more available, narrow the filter)" if len(result) > 100 else "")
    if not re.fullmatch(r"[a-z_]+\.[a-z0-9_]{1,120}", entity) or entity.endswith(".all"):
        raise ValueError("Choose one exact entity ID.")
    domain = entity.split(".")[0]
    if action == "run" and domain in RUN:
        service = "turn_on"
    elif action in ("on", "off") and domain in SWITCHES:
        service = "turn_" + action
    else:
        raise ValueError("Unsupported Home Assistant action or device.")
    warning = " This may trigger multiple actions." if domain in RUN else ""
    ask(f"Home Assistant: {action} {entity}?{warning}", url)
    check()
    request(url, token, f"services/{domain}/{service}", {"entity_id": entity})
    return f"Home Assistant accepted {action} for {entity}."
