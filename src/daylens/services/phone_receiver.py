"""Check or start the separately installed local Daylog receiver."""

from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import socket
import sys

import psutil


_RECEIVER_TASK = "DayLens Daylog iPhone Receiver"


@dataclass(frozen=True)
class ReceiverStatus:
    state: str
    url: str = ""
    interface: str = ""


def pairing_key_path() -> Path | None:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "DayLens" / "iphone-screen-time" / "pairing-key.txt"
    return None


def _receiver_health(address: str, port: int) -> bool:
    connection = HTTPConnection(address, port, timeout=1)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        if response.status != 200:
            return False
        data = json.loads(response.read(4096))
        return isinstance(data, dict) and data.get("service") == "daylog-screen-time" and data.get("status") == "ok"
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        connection.close()


def receiver_status(port: int = 8765) -> ReceiverStatus:
    listeners = {
        item.laddr.ip for item in psutil.net_connections(kind="tcp4")
        if item.status == psutil.CONN_LISTEN and item.laddr and item.laddr.port == port
    }
    if not listeners:
        return ReceiverStatus("Stopped")
    for interface, addresses in psutil.net_if_addrs().items():
        for endpoint in addresses:
            if endpoint.family != socket.AF_INET:
                continue
            address = IPv4Address(endpoint.address)
            if address.is_loopback or address.is_link_local or address.is_unspecified:
                continue
            if (str(address) in listeners or "0.0.0.0" in listeners) and _receiver_health(str(address), port):
                return ReceiverStatus("Running", f"http://{address}:{port}", interface)
    return ReceiverStatus("PortInUse")


def start_registered_receiver() -> ReceiverStatus:
    """Request the fixed, separately registered Windows task."""
    if sys.platform != "win32":
        raise RuntimeError("接收端管理仅在 Windows 上可用。")
    import pythoncom
    import pywintypes
    from win32com.client import Dispatch

    pythoncom.CoInitialize()
    try:
        scheduler = Dispatch("Schedule.Service")
        scheduler.Connect()
        receiver = scheduler.GetFolder("\\").GetTask(_RECEIVER_TASK)
        if not receiver.Enabled:
            raise RuntimeError("接收端任务尚未启用，请查看部署说明。")
        receiver.Run("")
    except pywintypes.com_error as error:
        raise RuntimeError("无法启动已注册接收端，请查看部署说明和 Windows 任务计划程序。") from error
    finally:
        pythoncom.CoUninitialize()
    return ReceiverStatus("Starting")
