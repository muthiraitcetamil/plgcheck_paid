#!/usr/bin/env python3
"""Shows whether THIS computer can reach Gmail's mail servers, and why not. Run:  python3 check_network.py
No Django needed. It only opens connections; nothing is sent."""
import socket

TIMEOUT = 8


def try_connect(host, port):
    """[(family_label, ok, detail)] for each address of the host."""
    out = []
    for family, label in ((socket.AF_INET, "IPv4"), (socket.AF_INET6, "IPv6")):
        try:
            infos = socket.getaddrinfo(host, port, family, socket.SOCK_STREAM)
        except socket.gaierror as exc:
            out.append((label, False, "no address found", str(exc.strerror)))
            continue
        for af, kind, proto, _c, addr in infos[:2]:
            s = socket.socket(af, kind, proto)
            s.settimeout(TIMEOUT)
            try:
                s.connect(addr)
                out.append((label, True, addr[0], "connected"))
            except socket.timeout:
                out.append((label, False, addr[0], "timed out (something silently drops the connection)"))
            except OSError as exc:
                out.append((label, False, addr[0], exc.strerror or str(exc)))
            finally:
                s.close()
    return out


print("Checking connections to Gmail (up to about 1 minute if blocked)...\n")
gmail_ok, v4_failed = False, []
for port in (587, 465):
    res = try_connect("smtp.gmail.com", port)
    ok = any(r[1] for r in res)
    gmail_ok = gmail_ok or ok
    print(f"[{'OK     ' if ok else 'BLOCKED'}] smtp.gmail.com : {port}")
    for label, good, addr, detail in res:
        print(f"      {label}  {addr:<42} {detail}")
        if label == "IPv4" and not good:
            v4_failed.append(detail)

try:
    socket.create_connection(("www.google.com", 443), TIMEOUT).close()
    web_ok = True
except OSError:
    web_ok = False
print(f"\n[{'OK     ' if web_ok else 'BLOCKED'}] ordinary websites (www.google.com : 443)")

print("\n================ RESULT ================")
if gmail_ok:
    print("Gmail can be reached from here. Use the admin panel: System Settings > Email, then [ SEND TEST EMAIL ].")
elif not web_ok:
    print("This computer has no working internet connection. Fix Wi-Fi / cable / VPN first.")
else:
    print("The internet works, but Gmail's mail ports (587 and 465) cannot be reached from this network.")
    if any("timed out" in d for d in v4_failed):
        print("The IPv4 attempts TIME OUT: a firewall, router, VPN or ISP is silently dropping mail traffic.")
    elif any("refused" in d.lower() for d in v4_failed):
        print("The IPv4 attempts are REFUSED: a firewall is actively rejecting mail ports.")
    elif v4_failed:
        print("The IPv4 attempts fail with:", "; ".join(sorted(set(v4_failed))))
    print("(Messages like 'Network is unreachable' on IPv6 lines are normal when you have no IPv6; ignore them.)")
    print("What to try, in this order:")
    print("  1. Turn off any VPN / proxy, then run this script again.")
    print("  2. Connect the computer to a phone hotspot and run it again. If Gmail then works, the first")
    print("     network (ISP / college / office Wi-Fi / router firewall) is blocking mail ports; ask them to allow 587 or 465.")
    print("  3. Check the local firewall:  sudo ufw status   (outgoing must be allowed).")
