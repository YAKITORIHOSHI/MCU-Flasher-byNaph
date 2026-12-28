"""Runs with the rights of an administrator while boards are open to the network, started by sim/lan.py.

It does three things and nothing else: give this computer one more address of its own network, let connections to that
address through the firewall, and take both back. It ends, and tidies up, as soon as the Simulator does. It uses Python
alone, because it runs without the app's folders."""

import ipaddress
import json
import os
import shutil
import socket
import subprocess
import sys
import threading

LIFE = 90  # seconds that Linux keeps an address if this program is killed


def run(*command) -> str:
    """Run a system tool and return why it failed, or nothing."""
    hidden = {"creationflags": 0x08000000} if os.name == "nt" else {}
    done = subprocess.run(command, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL, timeout=20, **hidden)
    return "" if done.returncode == 0 else (done.stderr or done.stdout).strip() or f"{command[0]} failed"


class Linux:
    def __init__(self, adapter, _program):
        self.adapter = adapter
        tool = shutil.which("firewall-cmd")
        self.firewalld = tool if tool and not run(tool, "--state") else None
        self.iptables = None if self.firewalld else shutil.which("iptables")

    def add(self, address) -> str:
        # Preferred for no time at all: this computer never uses it for connections of its own.
        return run("ip", "address", "replace", f"{address}/32", "dev", self.adapter, "valid_lft", str(LIFE), "preferred_lft", "0")

    def allow(self, address, on) -> None:
        if self.firewalld:
            rule = f'rule family="ipv4" destination address="{address}" accept'
            run(self.firewalld, ("--add" if on else "--remove") + f"-rich-rule={rule}")  # until the next start only
        elif self.iptables:
            run(self.iptables, "-w", "-I" if on else "-D", "INPUT", "-d", address, "-p", "tcp", "-j", "ACCEPT")

    def drop(self, address) -> None:
        run("ip", "address", "del", f"{address}/32", "dev", self.adapter)


class Windows:
    def __init__(self, adapter, program):
        self.adapter, self.program = int(adapter), program

    def _row(self, address):
        import ctypes
        row = ctypes.create_string_buffer(80)  # MIB_UNICASTIPADDRESS_ROW
        self.tool = ctypes.windll.iphlpapi
        self.tool.InitializeUnicastIpAddressEntry(row)
        row[0:2] = (2).to_bytes(2, "little")  # AF_INET
        row[4:8] = socket.inet_aton(address)
        row[40:44] = self.adapter.to_bytes(4, "little")
        row[60:61] = b"\x20"  # a network of one address
        row[61:62] = b"\1"  # SkipAsSource: this computer never uses it for connections of its own
        return row

    def add(self, address) -> str:
        row = self._row(address)
        code = self.tool.CreateUnicastIpAddressEntry(row)
        return "" if code in (0, 5010) else f"Windows refused the address {address} ({code})."  # 5010: it has it already

    def allow(self, address, on) -> None:
        name = f"name=MCU Simulator board {address}"
        run("netsh", "advfirewall", "firewall", "delete", "rule", name)
        if on:
            run("netsh", "advfirewall", "firewall", "add", "rule", name, "dir=in", "action=allow", "protocol=TCP",
                f"localip={address}", f"program={self.program}")

    def drop(self, address) -> None:
        self.tool.DeleteUnicastIpAddressEntry(self._row(address))


def main(adapter, network, port=None, word=None, program=None) -> None:
    network = ipaddress.IPv4Network(network)
    if port is None:
        line = socket.socket(fileno=os.dup(0))
    else:
        line = socket.create_connection(("127.0.0.1", int(port)), 5)
        line.settimeout(None)
        line.sendall(word.encode())
    system = (Windows if os.name == "nt" else Linux)(adapter, program)
    mine, guard, over = set(), threading.Lock(), threading.Event()

    def say(message, files=()):
        data = json.dumps(message).encode() + b"\n"
        try:
            if files:
                socket.send_fds(line, [data], files)
            else:
                line.sendall(data)
        except OSError:
            pass

    def checked(address) -> str:
        """Only an address of the network that this program was started for."""
        value = ipaddress.IPv4Address(address)
        if value not in network or value in (network[0], network[-1]):
            raise ValueError(f"{address} is not in {network}")
        return str(value)

    def keep():
        while not over.wait(LIFE / 3):
            with guard:
                for address in mine:
                    system.add(address)

    if os.name != "nt":
        threading.Thread(target=keep, daemon=True).start()

    def obey(request):
        if "add" in request:
            address = checked(request["add"])
            with guard:
                if problem := system.add(address):
                    say({"problem": problem})
                    return
                mine.add(address)
                system.allow(address, True)
            say({"has": address})
        elif "drop" in request:
            address = checked(request["drop"])
            with guard:
                if address in mine:
                    mine.discard(address)
                    system.allow(address, False)
                    system.drop(address)
        elif "listen" in request:
            address, number = checked(request["listen"][0]), int(request["listen"][1])
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
                try:
                    if address not in mine:
                        raise OSError
                    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    server.bind((address, number))
                    server.listen(16)
                except OSError:
                    say({"listens": [address, number]})
                else:
                    say({"listens": [address, number]}, [server.fileno()])

    say({"ready": True})
    rest = b""
    try:
        while True:
            try:
                data = line.recv(65536)
            except OSError:
                break
            if not data:
                break
            *lines, rest = (rest + data).split(b"\n")
            for text in lines:
                try:
                    obey(json.loads(text))
                except (ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError, OSError) as problem:
                    say({"problem": str(problem)})
    finally:
        over.set()
        with guard:
            for address in mine:
                system.allow(address, False)
                system.drop(address)


if __name__ == "__main__":
    main(*sys.argv[1:])
