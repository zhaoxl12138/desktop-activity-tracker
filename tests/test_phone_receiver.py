import socket
from types import SimpleNamespace

from daylens.services import phone_receiver


def test_receiver_status_only_probes_a_listening_local_address(monkeypatch):
    monkeypatch.setattr(
        phone_receiver.psutil, "net_connections",
        lambda **_: [SimpleNamespace(
            status=phone_receiver.psutil.CONN_LISTEN,
            laddr=SimpleNamespace(ip="192.168.1.20", port=8765),
        )],
    )
    monkeypatch.setattr(
        phone_receiver.psutil, "net_if_addrs",
        lambda: {
            "unused": [SimpleNamespace(family=socket.AF_INET, address="10.1.2.3")],
            "Wi-Fi": [SimpleNamespace(family=socket.AF_INET, address="192.168.1.20")],
        },
    )
    probes = []
    monkeypatch.setattr(phone_receiver, "_receiver_health", lambda *args: probes.append(args) or True)
    assert phone_receiver.receiver_status() == phone_receiver.ReceiverStatus(
        "Running", "http://192.168.1.20:8765", "Wi-Fi"
    )
    assert probes == [("192.168.1.20", 8765)]


def test_receiver_start_requests_only_the_fixed_registered_task(monkeypatch):
    import pythoncom
    from win32com import client

    actions = []
    task = SimpleNamespace(Enabled=True, Run=lambda argument: actions.append(("run", argument)))
    folder = SimpleNamespace(GetTask=lambda name: actions.append(("task", name)) or task)
    scheduler = SimpleNamespace(
        Connect=lambda: actions.append("connect"),
        GetFolder=lambda name: actions.append(("folder", name)) or folder,
    )
    monkeypatch.setattr(client, "Dispatch", lambda name: actions.append(("dispatch", name)) or scheduler)
    monkeypatch.setattr(pythoncom, "CoInitialize", lambda: actions.append("initialize"))
    monkeypatch.setattr(pythoncom, "CoUninitialize", lambda: actions.append("uninitialize"))
    assert phone_receiver.start_registered_receiver().state == "Starting"
    assert actions == [
        "initialize", ("dispatch", "Schedule.Service"), "connect", ("folder", "\\"),
        ("task", "DayLens Daylog iPhone Receiver"), ("run", ""), "uninitialize",
    ]


def test_receiver_health_does_not_follow_redirects(monkeypatch):
    called = []

    def response():
        return SimpleNamespace(status=302, read=lambda *_: called.append("unexpected body"))

    def connection(address, port, timeout):
        called.append((address, port, timeout))
        return SimpleNamespace(
            request=lambda method, path: called.append((method, path)),
            getresponse=response,
            close=lambda: called.append("closed"),
        )

    monkeypatch.setattr(phone_receiver, "HTTPConnection", connection)
    assert phone_receiver._receiver_health("192.168.1.20", 8765) is False
    assert called == [("192.168.1.20", 8765, 1), ("GET", "/health"), "closed"]
