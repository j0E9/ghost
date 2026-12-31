"""
netcheck.py - what is on the user's own network: who is there, what each device is, and what it leaves open.

Only used on a network the user has said is theirs, and only on private addresses. It looks for
devices, asks them what they are and which common ports answer. It never signs in or tries passwords.
"""

import http.client
import ipaddress
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import psutil

import system

# port -> what answers there
PORTS = {21: "file transfer (FTP)", 22: "remote login (SSH)", 23: "Telnet", 80: "web page", 443: "secure web page",
         445: "shared folders", 515: "printing", 554: "camera video", 631: "printing", 1883: "smart home messages",
         3389: "remote desktop", 5000: "web page", 5555: "Android debugging", 5900: "screen sharing", 8008: "casting",
         8009: "casting", 8080: "web page", 8123: "Home Assistant", 9100: "printing", 32400: "Plex", 62078: "iPhone or iPad"}
USES = {80: "open its web page", 443: "open its web page", 5000: "open its web page", 8080: "open its web page",
        445: "open its shared folders", 631: "print on it, once it is added as a printer",
        9100: "print on it, once it is added as a printer", 22: "help you sign in over SSH",
        3389: "open Remote Desktop to it", 8009: "cast to it from your browser", 8123: "open Home Assistant",
        32400: "open Plex", 554: "show you how to watch its video"}
OPEN = {23: (2, "Telnet is open. It has no encryption, and attackers look for it. Turn it off if you can"),
        5555: (2, "Android debugging is open to the whole network. Anyone on it could take over the device"),
        21: (1, "File transfer (FTP) is open. It sends passwords without encryption"),
        5900: (1, "Screen sharing is open. Check that it has a strong password"),
        1883: (1, "Smart home messages may be readable without encryption"),
        554: (1, "It offers camera video. Check that it is yours and has its own password")}


def private(ip):
    """May Ghost talk to this address? Only to home networks, never to the internet or to this computer."""
    try:
        address = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return any(address in ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def judge(device):
    return [OPEN[p] for p in device["ports"] if p in OPEN]


class Network:
    def where(self):
        """(address of the router, its hardware address), or None without a private network."""
        found = system.network()
        if not found or not private(found[0]) or found[0] not in found[1]:
            return None
        return found[0], found[1][found[0]]

    def name(self):
        try:
            return system.network_name()
        except Exception:
            return ""

    def sweep(self, stop):
        """{address: hardware address} of everybody on the network now.

        One small packet to each address makes the computer ask who has it; it needs no answer."""
        router, _ = self.where() or ("", "")
        mine = next((a for rows in psutil.net_if_addrs().values() for a in rows if a.family == socket.AF_INET and a.netmask
                     and private(a.address) and ipaddress.ip_address(router or "0.0.0.0")
                     in ipaddress.ip_network(f"{a.address}/{a.netmask}", False)), None)
        if not mine:
            return {}
        area = ipaddress.ip_network(f"{mine.address}/{mine.netmask}", False)
        if area.num_addresses > 256:  # a big network: only the part around this computer
            area = ipaddress.ip_network(f"{mine.address}/24", False)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for host in area.hosts():
                if stop.is_set():
                    return {}
                if str(host) != mine.address:
                    try:
                        s.sendto(b"", (str(host), 9))  # port 9 means "throw this away"
                    except OSError:
                        pass
                    time.sleep(.004)
        stop.wait(1.5)
        after = system.network()
        if not after or after[0] != router:  # moved to another network meanwhile
            return {}
        return {ip: mac for ip, mac in after[1].items() if private(ip) and ipaddress.ip_address(ip) in area
                and ip not in (router, mine.address, str(area.broadcast_address)) and mac not in ("ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00")
                and not int(mac[:2], 16) & 1}


def is_open(ip, port, seconds=.8):
    try:
        with socket.create_connection((ip, port), seconds):
            return True
    except OSError:
        return False


def fetch(ip, port, path="/", secure=False, most=60_000):
    """A page of the device itself. Never follows it to another address."""
    import ssl
    if secure:  # home devices sign their own certificates; nothing private is sent
        trust = ssl.create_default_context()
        trust.check_hostname, trust.verify_mode = False, ssl.CERT_NONE
        conn = http.client.HTTPSConnection(ip, port, timeout=3, context=trust)
    else:
        conn = http.client.HTTPConnection(ip, port, timeout=3)
    try:
        conn.request("GET", path)
        return conn.getresponse().read(most).decode("utf-8", "replace")
    except (OSError, http.client.HTTPException, ValueError):
        return ""
    finally:
        conn.close()


def introduce(ip):
    """What the device says about itself to others on the network (UPnP): {"name", "maker"}."""
    ask = (f"M-SEARCH * HTTP/1.1\r\nHOST: {ip}:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 1\r\nST: upnp:rootdevice\r\n\r\n").encode()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(2)
            s.sendto(ask, (ip, 1900))
            answer, sender = s.recvfrom(4000)
        place = urlsplit(re.search(rb"^location:\s*(\S+)", answer, re.I | re.M)[1].decode("ascii"))
        if sender[0] != ip or place.hostname != ip or place.scheme != "http":
            return {}
        page = fetch(ip, place.port or 80, (place.path or "/") + (f"?{place.query}" if place.query else ""))
    except (OSError, ValueError, TypeError, UnicodeError):
        return {}
    say = lambda tag: next(iter(re.findall(rf"<{tag}>([^<]{{1,200}})</{tag}>", page)), "").strip()
    model = say("modelName")
    name = say("friendlyName")
    return {"name": f"{name} ({model})" if name and model and model not in name else name or model, "maker": say("manufacturer")}


def identify(ip, stop=None):
    """Which common ports answer, and its name if it tells one: {"name", "maker", "ports", "does"}."""
    if not private(ip):
        raise ValueError("Only devices on your own network")
    with ThreadPoolExecutor(len(PORTS)) as pool:
        ports = [p for p, yes in zip(PORTS, pool.map(lambda p: is_open(ip, p), PORTS)) if yes]
    told = introduce(ip)
    name = told.get("name", "")
    if not name:
        found = []
        ask = threading.Thread(target=lambda: found.append(_host(ip)), daemon=True)  # it has no time limit of its own
        ask.start()
        ask.join(3)
        name = found[0] if found else ""
    if not name:
        for port in (p for p in (80, 8080, 443, 5000) if p in ports):
            title = re.search(r"<title[^>]*>([^<]{1,120})</title>", fetch(ip, port, secure=port == 443), re.I)
            if title and title[1].strip():
                name = title[1].strip()
                break
    does = {"printer"} if {515, 631, 9100} & set(ports) else set()
    does |= {"camera"} if 554 in ports else set()
    does |= {"phone"} if 62078 in ports else set()
    return {"name": name or f"{'Printer' if 'printer' in does else 'Camera' if 'camera' in does else 'Device'} at {ip}",
            "maker": told.get("maker", ""), "ports": ports, "does": sorted(does)}


def _host(ip):
    try:
        name = socket.gethostbyaddr(ip)[0]
        return "" if name == ip else name.split(".")[0]
    except OSError:
        return ""


# ---- Talking through a port ----------------------------------------------
def talk(place, text, check, seconds=4, most=4000):
    """Send text through a serial port ("COM3", 9600) or a network port ("192.168.1.20", 80), and return the answer."""
    where, number = place
    data, answer, end = text.encode("utf-8"), b"", time.monotonic() + seconds
    if private(where):
        with socket.create_connection((where, number), 4) as s:
            s.settimeout(.3)
            s.sendall(data)
            while len(answer) < most and time.monotonic() < end:
                check()
                try:
                    more = s.recv(most)
                except TimeoutError:
                    if answer:
                        break
                    continue
                if not more:
                    break
                answer += more
    else:
        import serial
        with serial.Serial(where, number, timeout=.3, write_timeout=3) as s:
            s.write(data)
            while len(answer) < most and time.monotonic() < end:
                check()
                more = s.read(most)
                if not more and answer:
                    break
                answer += more
    return answer[:most].decode("utf-8", "replace")
