"""Local chat-assisted pairing with the original owner profile. No permanent key is displayed."""
import argparse
import secrets
import sys
import urllib.error

import agent


def approve(owner, application, code, device, seat):
    state = agent.api(owner, "state")
    item = next((r for r in state["applications"] if r["id"] == application), None)
    if (not item or item["status"] != "pending" or item["device"] != device
            or not code.isascii() or not secrets.compare_digest(item["code"], code.upper())):
        raise SystemExit("Заявка, устройство или номер не совпадают.")
    if not any(s["id"] == seat and seat != 1 and item["names"] == [s["name"]]
               for s in state["seats"]):
        raise SystemExit("Имя в заявке должно совпадать с именем одного существующего агента.")
    agent.api(owner, "decide", {"id": application, "action": "approve", "plan": [{"seat": seat}]})


def main():
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("invite")
    confirm = commands.add_parser("approve")
    confirm.add_argument("application", type=int)
    confirm.add_argument("code")
    confirm.add_argument("--device", required=True)
    confirm.add_argument("--seat", type=int, required=True)
    args = parser.parse_args()
    owner = agent.load("owner")
    if args.action == "invite":
        result = agent.api(owner, "invite", {})
        print(agent.BASE + "#join=" + result["token"])
    else:
        approve(owner, args.application, args.code, args.device, args.seat)
        print("Заявка одобрена. На втором устройстве выполните finish.")


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as error:
        sys.exit(f"HTTP {error.code}")
