"""Execute one trusted metric plugin behind a process and deadline boundary."""

import json
import socket
import sys

from .collectors import MAX_MESSAGE, _encode, load


def worker(fd):
    with socket.socket(fileno=fd) as channel, channel.makefile("rb") as input_stream:
        plugin = None
        handle = None
        begun = False
        while True:
            line = input_stream.readline(MAX_MESSAGE + 1)
            if not line or len(line) > MAX_MESSAGE or not line.endswith(b"\n"):
                return
            request = json.loads(line)
            phase = request["phase"]
            try:
                if phase == "begin":
                    plugin, version = load(request["kind"])
                    if getattr(plugin, "interface_version", None) != request["version"]:
                        raise ValueError("Incompatible collector interface.")
                    handle = plugin.begin(request["context"], request["parameters"])
                    begun = True
                    value = {"package_version": version}
                elif phase == "observe" and begun:
                    observe = getattr(plugin, "observe", None)
                    value = {"observation": observe(handle, request["checkpoint"]) if observe else None}
                elif phase == "finish" and begun:
                    value = {"collection": plugin.finish(handle, request["binding"])}
                elif phase == "close" and begun:
                    plugin.close(handle)
                    value = {}
                else:
                    raise ValueError("Unexpected collector phase.")
                response = _encode({"ok": True, **value})
            except Exception:
                response = _encode({"ok": False})
            channel.sendall(response)
            if phase == "close":
                return


if __name__ == "__main__":
    worker(int(sys.argv[1]))
