import re
import time
import threading
import miniupnpc
import argparse
import httpx

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from rich.console import Console

console = Console()

parser = argparse.ArgumentParser(
    description="Утилита для определения серого/белого IP"
)

parser.add_argument("-s", "--server-timeout", help="Таймаут тестового сервера", type=float, default=10.0)
parser.add_argument("-p", "--port", help="Порт тестового сервера", type=int, default=5781)
parser.add_argument("-c", "--no-censored", help="Не скрывать IP", action="store_true")

args = parser.parse_args()

serverState = threading.Event()


def censoreIP(ip):
    if args.no_censored:
        return ip

    return re.sub(r"\d", "*", ip)


def getGlobalIP():
    console.print("Получение глобального IP...")

    response = httpx.get(
        "https://portchecker.io/api/me",
        timeout=10
    )

    response.raise_for_status()

    ip = response.text.strip()

    console.print(
        f"IP получен: [green bold]{censoreIP(ip)}[/green bold]"
    )

    return ip


def findRouter(hostIP):
    upnp = miniupnpc.UPnP()
    upnp.discoverdelay = 5000

    console.print("Поиск роутера...")

    if not upnp.discover():
        console.print("[red]Роутер не найден[/red]")
        return None

    upnp.selectigd()

    routerIP = upnp.externalipaddress()
    localIP = upnp.lanaddr

    console.print("Роутер найден")

    console.print(
        f"IP от роутера: [green]{censoreIP(routerIP)}[/green]"
    )

    console.print(f"Локальный IP: {localIP}")

    if routerIP != hostIP:
        console.print(
            "[yellow]Внимание: IP от роутера и глобальный IP различаются[/yellow]"
        )

    return upnp


class ServerHandler(BaseHTTPRequestHandler):

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"UPnP test server")

    def log_message(self, *args):
        pass


class ProbeServer(ThreadingHTTPServer):

    def __init__(self, address, handler):
        super().__init__(address, handler)
        self.connectionEvent = threading.Event()

    def get_request(self):
        request, address = super().get_request()

        # Фиксируем TCP-подключение, даже если HTTP-запроса нет
        self.connectionEvent.set()

        return request, address


def routeUPNP(router, port, localIP):
    router.addportmapping(
        port,
        "TCP",
        localIP,
        port,
        "UPnP test",
        ""
    )

    console.print("Правило UPnP добавлено")


def unRouteUPNP(router, port):
    try:
        router.deleteportmapping(port, "TCP")
        console.print("Правило UPnP удалено")
    except Exception as e:
        console.print(f"Ошибка удаления правила: [bold red]{e}[/bold red]")


def checkPort(globalIP, port):
    console.print("Проверка порта запущена...")

    deadline = time.monotonic() + args.server_timeout

    while time.monotonic() < deadline:
        try:
            response = httpx.get(
                f"https://portchecker.io/api/{globalIP}/{port}",
                timeout=5
            )

            response.raise_for_status()

            result = response.text.strip().lower() == "true"
            console.print(
                f"Получено состояние внешней проверки порта: [bold green]{"да" if result else "нет"}[/bold green]"
            )

            if result:
                return True

        except httpx.HTTPError as e:
            console.print(f"Ошибка: [bold red]{e}[/bold red]")
            return False

        time.sleep(1)

    console.print(
        f"Получено состояние внешней проверки порта: [bold green]нет[/bold green]"
    )
    return False


def main():
    router = None
    server = None
    serverThread = None
    mapped = False

    try:
        globalIP = getGlobalIP()

        router = findRouter(globalIP)

        if router is None:
            return

        localIP = router.lanaddr

        server = ProbeServer(
            ("0.0.0.0", args.port),
            ServerHandler
        )

        serverThread = threading.Thread(
            target=server.serve_forever,
            daemon=True
        )

        serverThread.start()

        console.print(
            f"Тестовый сервер запущен на порту [bold green]{args.port}[/bold green]"
        )

        routeUPNP(router, args.port, localIP)
        mapped = True

        portState = checkPort(globalIP, args.port) # Смог ли сайт достучаться

        serverState = server.connectionEvent.is_set() # Смог ли сервер принять

        console.print(
            f"Получено состояние серверной проверки порта: [bold green]{"да" if serverState else "нет"}[/bold green]"
        )

        if portState and serverState:
            console.print("[bold green]Порт доступен из интернета! (белый IP)[/bold green]")
        else:
            console.print("[bold red]Входящее подключение не подтверждено (серый IP)[/bold red]")
    except Exception as e:
        console.print(f"\nОшибка: [bold red]{e}[/bold red]")

    finally:
        if mapped and router:
            unRouteUPNP(router, args.port)

        if server:
            server.shutdown()
            server.server_close()

        if serverThread:
            serverThread.join(timeout=2)


if __name__ == "__main__":
    main()